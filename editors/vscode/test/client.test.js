'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { AcpClient } = require('../lib/client');

const FAKE = path.join(__dirname, 'fake_acp_server.js');

function make(overrides = {}) {
  const events = { updates: [], asked: [], errors: [], exits: [] };
  const client = new AcpClient({
    command: process.execPath,
    args: [FAKE],
    cwd: process.cwd(),
    spawn,
    onUpdate: (update) => events.updates.push(update),
    onPermission: async (params) => {
      events.asked.push(params);
      return overrides.answer === undefined ? { outcome: 'selected', optionId: 'allow' } : overrides.answer;
    },
    onError: (message) => events.errors.push(message),
    onExit: (code) => events.exits.push(code),
  });
  return { client, events };
}

test('start, prompt, stream, permission ask, refused fs write, end of turn', async () => {
  const { client, events } = make();
  await client.start();
  const stop = await client.prompt('there');
  assert.strictEqual(stop, 'end_turn');
  const text = events.updates.filter((u) => u.sessionUpdate === 'agent_message_chunk').map((u) => u.content.text).join('');
  assert.strictEqual(text, 'Hello there');
  assert.strictEqual(events.asked.length, 1);
  assert.strictEqual(events.asked[0].options[1].optionId, 'reject');
  const last = events.updates[events.updates.length - 1];
  assert.strictEqual(last.status, 'completed');
  assert.strictEqual(last.content[0].content.text, 'fs:-32601');
  client.dispose();
});

test('a prompt may be a list of content blocks, so attachments travel with the text', async () => {
  const { client, events } = make();
  await client.start();
  const blocks = [{ type: 'text', text: 'there' }, { type: 'resource', resource: { uri: 'file:///w/a.py#L1-2', text: 'x' } }];
  assert.strictEqual(await client.prompt(blocks), 'end_turn');
  const text = events.updates.filter((u) => u.sessionUpdate === 'agent_message_chunk').map((u) => u.content.text).join('');
  assert.strictEqual(text, 'Hello there [resource file:///w/a.py#L1-2]');
  client.dispose();
});

test('a rejected or dismissed permission ask fails the tool call', async () => {
  const { client, events } = make({ answer: { outcome: 'cancelled' } });
  await client.start();
  await client.prompt('x');
  assert.strictEqual(events.updates[events.updates.length - 1].status, 'failed');
  client.dispose();
});

test('a permission handler that throws counts as a refusal', async () => {
  const events = { updates: [] };
  const client = new AcpClient({
    command: process.execPath,
    args: [FAKE],
    cwd: process.cwd(),
    spawn,
    onUpdate: (update) => events.updates.push(update),
    onPermission: async () => {
      throw new Error('ui broke');
    },
    onError: () => {},
    onExit: () => {},
  });
  await client.start();
  await client.prompt('x');
  assert.strictEqual(events.updates[events.updates.length - 1].status, 'failed');
  client.dispose();
});

test('cancel ends a running prompt as cancelled', async () => {
  const { client } = make();
  await client.start();
  const running = client.prompt('hang');
  setTimeout(() => client.cancel(), 50);
  assert.strictEqual(await running, 'cancelled');
  client.dispose();
});

test('a missing program gives a clear message', async () => {
  const errors = [];
  const client = new AcpClient({
    command: 'arty-cli-does-not-exist',
    args: ['acp'],
    cwd: process.cwd(),
    spawn,
    onUpdate: () => {},
    onPermission: async () => ({ outcome: 'cancelled' }),
    onError: (message) => errors.push(message),
    onExit: () => {},
  });
  await assert.rejects(client.start(), /not found/);
  assert.match(errors[0], /arty-cli-does-not-exist/);
  assert.match(errors[0], /Arty for VS Code/);
});

test('dispose kills the child and later prompts fail', async () => {
  const { client, events } = make();
  await client.start();
  const pid = client.child.pid;
  client.dispose();
  await new Promise((resolve) => setTimeout(resolve, 200));
  assert.throws(() => process.kill(pid, 0));
  await assert.rejects(client.prompt('x'));
  assert.ok(events.exits.length <= 1);
});

test('the child is started without a shell and with an argument list', async () => {
  const calls = [];
  const client = new AcpClient({
    command: process.execPath,
    args: [FAKE, 'a b; rm -rf /'],
    cwd: process.cwd(),
    spawn: (command, args, options) => {
      calls.push({ command, args, options });
      return spawn(command, args, options);
    },
    onUpdate: () => {},
    onPermission: async () => ({ outcome: 'cancelled' }),
    onError: () => {},
    onExit: () => {},
  });
  await client.start();
  assert.strictEqual(calls[0].options.shell, false);
  assert.deepStrictEqual(calls[0].args, [FAKE, 'a b; rm -rf /']);
  client.dispose();
});

function makeWith(mode, extra = {}) {
  const events = { errors: [], exits: [] };
  const client = new AcpClient({
    command: process.execPath,
    args: [FAKE, mode],
    cwd: process.cwd(),
    spawn,
    onUpdate: () => {},
    onPermission: async () => ({ outcome: 'cancelled' }),
    onError: (message) => events.errors.push(message),
    onExit: (code, signal, tail) => events.exits.push({ code, signal, tail }),
    ...extra,
  });
  return { client, events };
}

test('when the program dies the last stderr lines come with the exit, cleaned', async () => {
  const { client, events } = makeWith('die');
  await assert.rejects(client.start());
  await new Promise((resolve) => setTimeout(resolve, 200));
  assert.strictEqual(events.exits.length, 1);
  assert.strictEqual(events.exits[0].code, 3);
  assert.strictEqual(events.exits[0].tail, 'first line\nfatal: [31mno login');
});

test('a null result gives a clear message', async () => {
  const { client } = makeWith('null-prompt');
  await client.start();
  await assert.rejects(client.prompt('x'), /without a usable result/);
  client.dispose();
});

test('disposing during start stops the start and leaves no process', async () => {
  const { client, events } = makeWith('slow-init');
  const starting = client.start();
  await new Promise((resolve) => setTimeout(resolve, 100));
  const pid = client.child.pid;
  client.dispose();
  await assert.rejects(starting, /stopped/);
  await new Promise((resolve) => setTimeout(resolve, 300));
  assert.throws(() => process.kill(pid, 0));
  assert.strictEqual(client.sessionId, null);
  assert.strictEqual(events.exits.length, 0);
});

test('an unfinished stderr line is capped to its last few thousand characters', () => {
  const { client } = makeWith('');
  client.keepStderr(Buffer.from('a'.repeat(100000) + 'END'));
  assert.ok(client.stderrPartial.length <= 4096);
  assert.ok(client.stderrTail().endsWith('END'));
});
