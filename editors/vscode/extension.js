'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const vscode = require('vscode');
const { AcpClient } = require('./lib/client');
const { confinePath } = require('./lib/paths');
const { panelHtml, makeNonce } = require('./lib/panel_html');
const { trustedSetting } = require('./lib/settings');
const { resolveProgram, DEFAULT_NAME } = require('./lib/program');
const { ChatEpoch, runTurn } = require('./lib/turn');
const { TextStore } = require('./lib/texts');
const { AttachmentList, decideAskSend, lineRangeOf, pick } = require('./lib/attachments');
const { toPanelMessage, diffOf, outcomeFor, cleanText } = require('./lib/view');

const VIEW_ID = 'arty.chat';
const DIFF_SCHEME = 'arty-proposed';
const EMPTY_TEXT = '';

class ProposedTexts {
  constructor() {
    this.store = new TextStore();
    this.counter = 0;
  }

  provideTextDocumentContent(uri) {
    return this.store.get(uri.toString());
  }

  add(name, side, text) {
    this.counter += 1;
    const uri = vscode.Uri.from({ scheme: DIFF_SCHEME, path: `/${this.counter}/${name}`, query: side });
    this.store.set(uri.toString(), text);
    return uri;
  }

  release(uris) {
    this.store.release(uris.map((uri) => uri.toString()));
  }

  clear() {
    this.store.clear();
  }
}

class ChatController {
  constructor(context, proposed) {
    this.context = context;
    this.proposed = proposed;
    this.view = null;
    this.client = null;
    this.starting = null;
    this.startingClient = null;
    this.busy = false;
    this.epoch = new ChatEpoch();
    this.attachments = new AttachmentList();
  }

  attach(view) {
    this.view = view;
    const mediaRoot = vscode.Uri.joinPath(this.context.extensionUri, 'media');
    view.webview.options = { enableScripts: true, localResourceRoots: [mediaRoot] };
    view.webview.html = panelHtml({
      cspSource: view.webview.cspSource,
      scriptUri: view.webview.asWebviewUri(vscode.Uri.joinPath(mediaRoot, 'panel.js')).toString(),
      styleUri: view.webview.asWebviewUri(vscode.Uri.joinPath(mediaRoot, 'panel.css')).toString(),
      nonce: makeNonce(),
    });
    view.webview.onDidReceiveMessage((message) => this.handleWebviewMessage(message));
    view.onDidDispose(() => {
      this.view = null;
    });
  }

  post(message) {
    if (this.view) this.view.webview.postMessage(message);
  }

  notice(text) {
    this.post({ type: 'notice', text });
  }

  workingFolder() {
    const folders = vscode.workspace.workspaceFolders;
    return folders && folders.length > 0 ? folders[0].uri.fsPath : null;
  }

  handleWebviewMessage(message) {
    if (!message || typeof message !== 'object') return;
    if (message.type === 'prompt' && typeof message.text === 'string') this.sendPrompt(message.text);
    else if (message.type === 'stop') this.stop();
    else if (message.type === 'removeAttachment' && Number.isInteger(message.id)) this.removeAttachment(message.id);
    else if (message.type === 'ready') this.showAttachments();
  }

  showAttachments() {
    this.post({ type: 'attachments', items: this.attachments.chips() });
  }

  removeAttachment(id) {
    this.attachments.remove(id);
    this.showAttachments();
  }

  attachSelection(editor) {
    const folder = this.workingFolder();
    if (!folder) throw new Error('Open a folder first: Arty works inside the first folder of the workspace.');
    const document = editor.document;
    if (document.isDirty) throw new Error('Save the file first: Arty reads the saved copy, so the lines you see must be the saved ones.');
    const inside = confinePath(folder, document.uri.fsPath);
    const selection = editor.selection;
    const range = lineRangeOf({
      startLine: selection.start.line,
      startCharacter: selection.start.character,
      endLine: selection.end.line,
      endCharacter: selection.end.character,
      isEmpty: selection.isEmpty,
    });
    const lines = [];
    for (let number = range.start; number <= range.end; number += 1) lines.push(document.lineAt(number - 1).text);
    const attachment = pick({
      path: path.relative(fs.realpathSync(folder), inside).split(path.sep).join('/'),
      startLine: range.start,
      endLine: range.end,
      pickedText: lines.join('\n'),
      wholeText: fs.readFileSync(inside, 'utf8'),
    });
    const id = this.attachments.add(attachment);
    this.showAttachments();
    return id;
  }

  async askAboutSelection() {
    const editor = vscode.window.activeTextEditor;
    if (!editor) return this.notice('Open a file and select some code first.');
    try {
      this.attachSelection(editor);
    } catch (error) {
      return this.notice(error.message);
    }
    await vscode.commands.executeCommand(`${VIEW_ID}.focus`);
    const chips = this.attachments.chips();
    const question = await vscode.window.showInputBox({
      title: 'Ask Arty about this',
      prompt: chips.map((chip) => chip.label).join(', '),
      placeHolder: 'Explain this, or describe the change you want. Escape keeps it attached for the panel.',
    });
    const decision = decideAskSend({ busy: this.busy, question });
    if (decision === 'busy') return this.notice('Arty is still answering, so your question was not sent. The attachment is kept: send it from the panel when it finishes.');
    if (decision === 'send') {
      this.post({ type: 'user', text: `${question.trim()}\n[attached: ${chips.map((chip) => chip.label).join(', ')}]` });
      await this.sendPrompt(question.trim());
    }
  }

  async ensureClient() {
    if (this.client) return this.client;
    if (this.starting) return this.starting;
    const folder = this.workingFolder();
    if (!folder) throw new Error('Open a folder first: Arty works inside the first folder of the workspace.');
    const settings = vscode.workspace.getConfiguration('arty');
    const extra = trustedSetting(settings.inspect('extraArgs'), []).filter((arg) => typeof arg === 'string');
    const setting = trustedSetting(settings.inspect('cliPath'), DEFAULT_NAME) || DEFAULT_NAME;
    const command = resolveProgram({
      setting,
      platform: process.platform,
      env: process.env,
      exists: (file) => fs.existsSync(file),
      join: path.join,
      isAbsolute: path.isAbsolute,
      delimiter: path.delimiter,
    });
    const client = new AcpClient({
      command,
      args: ['acp', ...extra],
      cwd: folder,
      spawn,
      onUpdate: (update) => this.showUpdate(update),
      onPermission: (params) => this.askPermission(params, folder),
      onError: (text) => this.notice(text),
      onExit: (code, signal, tail) => {
        const lastLines = tail ? `\n${tail}` : '';
        this.notice(`ArtyCode ended (${signal || code}). Start a new chat to continue.${lastLines}`);
        if (this.client === client) this.client = null;
        this.setBusy(false);
      },
    });
    this.startingClient = client;
    this.starting = client.start().then(
      () => {
        this.starting = null;
        this.startingClient = null;
        if (client.disposed) throw new Error('ArtyCode was stopped');
        this.client = client;
        return client;
      },
      (error) => {
        if (this.startingClient === client) {
          this.starting = null;
          this.startingClient = null;
        }
        client.dispose();
        throw error;
      }
    );
    return this.starting;
  }

  showUpdate(update) {
    const message = toPanelMessage(update);
    if (message) this.post(message);
  }

  setBusy(value) {
    this.busy = value;
    this.post({ type: 'busy', value });
  }

  async sendPrompt(text) {
    if (this.busy) return;
    const content = this.attachments.blocks(text, (relative) => vscode.Uri.file(path.join(this.workingFolder(), relative)).toString());
    this.attachments.clear();
    this.showAttachments();
    await runTurn({
      epoch: this.epoch,
      getClient: () => this.ensureClient(),
      content,
      ui: {
        notice: (message) => this.notice(message),
        endTurn: () => this.post({ type: 'endTurn' }),
        setBusy: (value) => this.setBusy(value),
      },
    });
  }

  stop() {
    if (this.client) this.client.cancel();
  }

  newChat() {
    this.epoch.next();
    this.attachments.clear();
    this.showAttachments();
    this.disposeClient();
    this.post({ type: 'reset' });
    this.setBusy(false);
  }

  disposeClient() {
    if (this.client) this.client.dispose();
    if (this.startingClient) this.startingClient.dispose();
    this.client = null;
    this.starting = null;
    this.startingClient = null;
    this.proposed.clear();
  }

  async showDiff(diff, folder) {
    let target;
    try {
      target = confinePath(folder, diff.path);
    } catch (error) {
      this.notice(`Not showing a diff: ${error.message}`);
      return [];
    }
    const name = path.relative(folder, target) || path.basename(target);
    const before = this.proposed.add(name, 'before', typeof diff.oldText === 'string' ? diff.oldText : EMPTY_TEXT);
    const after = this.proposed.add(name, 'after', diff.newText);
    await vscode.commands.executeCommand('vscode.diff', before, after, `Arty proposes: ${name}`, { preview: true, preserveFocus: true });
    return [before, after];
  }

  async askPermission(params, folder) {
    const toolCall = (params && params.toolCall) || {};
    const options = Array.isArray(params && params.options) ? params.options : [];
    const diff = diffOf(toolCall);
    const shown = diff ? await this.showDiff(diff, folder) : [];
    const names = options.map((option) => cleanText(option.name)).filter((name) => name);
    const title = cleanText(toolCall.title) || 'ArtyCode asks permission';
    const detail = diff ? `Review the diff in the editor first. Closing this question answers no.` : 'Closing this question answers no.';
    let chosen;
    try {
      chosen = await vscode.window.showWarningMessage(title, { modal: true, detail }, ...names);
    } finally {
      this.proposed.release(shown);
    }
    return outcomeFor(
      options.map((option) => ({ ...option, name: cleanText(option.name) })),
      chosen
    );
  }
}

function activate(context) {
  const proposed = new ProposedTexts();
  const controller = new ChatController(context, proposed);
  context.subscriptions.push(
    vscode.workspace.registerTextDocumentContentProvider(DIFF_SCHEME, proposed),
    vscode.window.registerWebviewViewProvider(
      VIEW_ID,
      { resolveWebviewView: (view) => controller.attach(view) },
      { webviewOptions: { retainContextWhenHidden: true } }
    ),
    vscode.commands.registerCommand('arty.newChat', () => controller.newChat()),
    vscode.commands.registerCommand('arty.askAboutSelection', () => controller.askAboutSelection()),
    vscode.commands.registerCommand('arty.stop', () => controller.stop()),
    vscode.commands.registerCommand('arty.openSettings', () =>
      vscode.commands.executeCommand('workbench.action.openSettings', '@ext:drew-codes-things.arty-for-vscode')
    ),
    { dispose: () => controller.disposeClient() }
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
