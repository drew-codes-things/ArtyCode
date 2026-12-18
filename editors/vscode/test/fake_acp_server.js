'use strict';
const readline = require('node:readline');

const lines = readline.createInterface({ input: process.stdin });
const waiting = new Map();
let nextId = 1000;

function send(message) {
  process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
}

function ask(method, params) {
  const id = nextId++;
  send({ id, method, params });
  return new Promise((resolve) => waiting.set(id, resolve));
}

function update(update) {
  send({ method: 'session/update', params: { sessionId: 's1', update } });
}

const DIFF = { type: 'diff', path: '/work/a.txt', oldText: 'one\n', newText: 'two\n' };

async function runPrompt(id, text) {
  if (text === 'hang') {
    waiting.set('cancel', () => send({ id, result: { stopReason: 'cancelled' } }));
    return;
  }
  update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'Hel' } });
  update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'lo ' + text } });
  update({ sessionUpdate: 'tool_call', toolCallId: 't1', title: 'Edit a.txt', kind: 'edit', status: 'pending', content: [DIFF] });
  const answer = await ask('session/request_permission', {
    sessionId: 's1',
    toolCall: { toolCallId: 't1', title: 'Edit a.txt?', status: 'pending', content: [DIFF] },
    options: [
      { optionId: 'allow', name: 'Allow', kind: 'allow_once' },
      { optionId: 'reject', name: 'Reject', kind: 'reject_once' },
    ],
  });
  const outcome = answer.result && answer.result.outcome;
  const allowed = outcome && outcome.outcome === 'selected' && outcome.optionId === 'allow';
  const fsAnswer = await ask('fs/write_text_file', { sessionId: 's1', path: '/etc/x', content: 'x' });
  update({
    sessionUpdate: 'tool_call_update',
    toolCallId: 't1',
    status: allowed ? 'completed' : 'failed',
    content: [{ type: 'content', content: { type: 'text', text: 'fs:' + (fsAnswer.error ? fsAnswer.error.code : 'ok') } }],
  });
  send({ id, result: { stopReason: 'end_turn' } });
}

const MODE = process.argv[2] || '';

lines.on('line', (line) => {
  const message = JSON.parse(line);
  if (MODE === 'die' && message.method === 'initialize') {
    process.stderr.write('first line\nfatal: \u001b[31mno login\n');
    process.exit(3);
  }
  if (MODE === 'null-prompt' && message.method === 'session/prompt') {
    send({ id: message.id, result: null });
    return;
  }
  if (MODE === 'slow-init' && message.method === 'initialize') {
    setTimeout(() => send({ id: message.id, result: { protocolVersion: 1 } }), 400);
    return;
  }
  if (message.method === undefined) {
    const resolve = waiting.get(message.id);
    waiting.delete(message.id);
    if (resolve) resolve(message);
    return;
  }
  if (message.method === 'initialize') {
    send({ id: message.id, result: { protocolVersion: 1, agentCapabilities: {}, authMethods: [] } });
  } else if (message.method === 'session/new') {
    if (!message.params.cwd) send({ id: message.id, error: { code: -32602, message: 'cwd missing' } });
    else send({ id: message.id, result: { sessionId: 's1' } });
  } else if (message.method === 'session/prompt') {
    runPrompt(message.id, message.params.prompt[0].text + message.params.prompt.slice(1).map((block) => ' [' + block.type + ' ' + block.resource.uri + ']').join(''));
  } else if (message.method === 'session/cancel') {
    const done = waiting.get('cancel');
    if (done) done();
  }
});
