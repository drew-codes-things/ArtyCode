(function () {
  'use strict';
  const vscode = acquireVsCodeApi();
  const log = document.getElementById('log');
  const input = document.getElementById('input');
  const send = document.getElementById('send');
  const form = document.getElementById('form');
  let currentAgent = null;
  let currentThought = null;
  const tools = new Map();

  function add(className, text) {
    const element = document.createElement('div');
    element.className = 'message ' + className;
    element.textContent = text;
    log.appendChild(element);
    log.scrollTop = log.scrollHeight;
    return element;
  }

  function append(kind, text) {
    if (kind === 'agent') {
      currentThought = null;
      currentAgent = currentAgent || add('agent', '');
      currentAgent.textContent += text;
    } else {
      currentAgent = null;
      currentThought = currentThought || add('thought', '');
      currentThought.textContent += text;
    }
    log.scrollTop = log.scrollHeight;
  }

  function showTool(message) {
    currentAgent = null;
    currentThought = null;
    let element = tools.get(message.id);
    if (!element) {
      element = add('tool', '');
      const title = document.createElement('div');
      title.className = 'title';
      const output = document.createElement('div');
      output.className = 'output';
      element.append(title, output);
      tools.set(message.id, element);
    }
    const title = element.querySelector('.title');
    const output = element.querySelector('.output');
    if (message.title) title.textContent = message.title + (message.status ? ' [' + message.status + ']' : '');
    else if (message.status) title.textContent = title.textContent.replace(/ \[[^\]]*\]$/, '') + ' [' + message.status + ']';
    if (message.output) output.textContent = message.output;
    element.classList.toggle('failed', message.status === 'failed');
  }

  function showPlan(entries) {
    currentAgent = null;
    add('tool', 'Plan\n' + entries.map((entry) => '- [' + entry.status + '] ' + entry.text).join('\n'));
  }

  const chips = document.getElementById('chips');
  let chipLabels = [];

  function showChips(items) {
    chips.textContent = '';
    chipLabels = items.map((item) => item.label);
    for (const item of items) {
      const chip = document.createElement('span');
      chip.className = 'chip';
      chip.title = item.preview;
      chip.textContent = item.label + ' ';
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'remove';
      remove.setAttribute('aria-label', 'Remove ' + item.label);
      remove.textContent = 'x';
      remove.addEventListener('click', () => vscode.postMessage({ type: 'removeAttachment', id: item.id }));
      chip.appendChild(remove);
      chips.appendChild(chip);
    }
  }

  function setBusy(busy) {
    send.disabled = busy;
    input.disabled = busy;
    if (!busy) input.focus();
  }

  window.addEventListener('message', (event) => {
    const message = event.data;
    if (message.type === 'agent' || message.type === 'thought') append(message.type, message.text);
    else if (message.type === 'tool') showTool(message);
    else if (message.type === 'plan') showPlan(message.entries);
    else if (message.type === 'notice') add('notice', message.text);
    else if (message.type === 'attachments') showChips(message.items);
    else if (message.type === 'user') add('user', message.text);
    else if (message.type === 'busy') setBusy(message.value);
    else if (message.type === 'reset') {
      log.textContent = '';
      tools.clear();
      currentAgent = null;
      currentThought = null;
    } else if (message.type === 'endTurn') {
      currentAgent = null;
      currentThought = null;
    }
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    add('user', chipLabels.length ? text + '\n[attached: ' + chipLabels.join(', ') + ']' : text);
    input.value = '';
    currentAgent = null;
    currentThought = null;
    vscode.postMessage({ type: 'prompt', text });
  });

  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  document.getElementById('stop').addEventListener('click', () => vscode.postMessage({ type: 'stop' }));
  vscode.postMessage({ type: 'ready' });
})();
