'use strict';
const { LineReader, Connection } = require('./rpc');
const { CANCELLED, cleanText } = require('./view');

const PROTOCOL_VERSION = 1;
const KILL_GRACE_MS = 1500;
const STDERR_TAIL_LINES = 8;
const STDERR_PARTIAL_CHARS = 4096;
const STOPPED_MESSAGE = 'ArtyCode was stopped';

class AcpClient {
  constructor({ command, args, cwd, spawn, onUpdate, onPermission, onError, onExit }) {
    this.command = command;
    this.args = args;
    this.cwd = cwd;
    this.spawn = spawn;
    this.onUpdate = onUpdate;
    this.onPermission = onPermission;
    this.onError = onError;
    this.onExit = onExit;
    this.child = null;
    this.connection = null;
    this.sessionId = null;
    this.disposed = false;
    this.stderrLines = [];
  }

  async start() {
    const child = this.launch();
    this.child = child;
    this.connection = new Connection((line) => this.writeLine(line));
    this.connection.onNotification('session/update', (params) => this.handleUpdate(params));
    this.connection.onRequest('session/request_permission', (params) => this.handlePermission(params));
    const reader = new LineReader(
      (line) => this.receiveLine(line),
      undefined,
      () => this.onError('ArtyCode sent a message that was too large and it was skipped.')
    );
    child.stdout.on('data', (chunk) => reader.push(chunk));
    child.stderr.on('data', (chunk) => this.keepStderr(chunk));
    child.on('exit', (code, signal) => this.handleExit(code, signal));
    await this.spawned(child);
    this.throwIfStopped();
    await this.connection.request('initialize', { protocolVersion: PROTOCOL_VERSION, clientCapabilities: {} });
    this.throwIfStopped();
    const created = await this.connection.request('session/new', { cwd: this.cwd, mcpServers: [] });
    this.throwIfStopped();
    if (!created || typeof created.sessionId !== 'string') throw new Error('ArtyCode did not open a session (no usable result)');
    this.sessionId = created.sessionId;
  }

  throwIfStopped() {
    if (this.disposed) throw new Error(STOPPED_MESSAGE);
  }

  keepStderr(chunk) {
    this.stderrPartial = (this.stderrPartial || '') + chunk.toString('utf8');
    const lines = this.stderrPartial.split('\n');
    this.stderrPartial = lines.pop().slice(-STDERR_PARTIAL_CHARS);
    this.stderrLines.push(...lines.map((line) => cleanText(line)).filter((line) => line.trim() !== ''));
    this.stderrLines = this.stderrLines.slice(-STDERR_TAIL_LINES);
  }

  stderrTail() {
    const lines = this.stderrPartial && this.stderrPartial.trim() ? [...this.stderrLines, cleanText(this.stderrPartial)] : this.stderrLines;
    return lines.slice(-STDERR_TAIL_LINES).join('\n');
  }

  launch() {
    return this.spawn(this.command, this.args, {
      cwd: this.cwd,
      shell: false,
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    });
  }

  spawned(child) {
    return new Promise((resolve, reject) => {
      child.once('spawn', resolve);
      child.once('error', (error) => {
        const message =
          error.code === 'ENOENT'
            ? `Arty for VS Code could not start "${this.command}": program not found. Install ArtyCode or set the arty-cli path in the Arty settings.`
            : `Arty for VS Code could not start "${this.command}": ${error.message}`;
        this.onError(message);
        reject(new Error(error.code === 'ENOENT' ? `${this.command} not found` : error.message));
      });
    });
  }

  writeLine(line) {
    if (this.child && this.child.stdin.writable) this.child.stdin.write(line);
  }

  receiveLine(line) {
    try {
      this.connection.receive(JSON.parse(line));
    } catch (error) {
      this.onError(`ArtyCode sent something that is not protocol JSON: ${error.message}`);
    }
  }

  handleUpdate(params) {
    if (params && params.sessionId === this.sessionId) this.onUpdate(params.update);
  }

  async handlePermission(params) {
    try {
      const outcome = await this.onPermission(params);
      return { outcome: outcome || CANCELLED };
    } catch (error) {
      this.onError(`The permission question failed and was answered as no: ${error.message}`);
      return { outcome: CANCELLED };
    }
  }

  handleExit(code, signal) {
    const failure = new Error(this.disposed ? STOPPED_MESSAGE : `ArtyCode ended (${signal || code})`);
    if (this.connection) this.connection.close(failure);
    if (!this.disposed) this.onExit(code, signal, this.stderrTail());
  }

  async prompt(content) {
    if (!this.sessionId) throw new Error('no ArtyCode session is open');
    const result = await this.connection.request('session/prompt', {
      sessionId: this.sessionId,
      prompt: Array.isArray(content) ? content : [{ type: 'text', text: content }],
    });
    if (!result || typeof result.stopReason !== 'string') throw new Error('ArtyCode answered without a usable result');
    return result.stopReason;
  }

  cancel() {
    if (this.sessionId && this.connection) this.connection.notify('session/cancel', { sessionId: this.sessionId });
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    const child = this.child;
    if (this.connection) this.connection.close(new Error(STOPPED_MESSAGE));
    if (!child || child.exitCode !== null) return;
    child.kill('SIGTERM');
    const timer = setTimeout(() => child.kill('SIGKILL'), KILL_GRACE_MS);
    timer.unref();
    child.once('exit', () => clearTimeout(timer));
  }
}

module.exports = { AcpClient };
