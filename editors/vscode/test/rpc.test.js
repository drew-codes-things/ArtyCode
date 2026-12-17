'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { LineReader, encode, Connection } = require('../lib/rpc');

test('encode writes one json line', () => {
  const line = encode({ method: 'x', params: { a: 1 } });
  assert.strictEqual(line, '{"jsonrpc":"2.0","method":"x","params":{"a":1}}\n');
});

test('line reader joins split chunks and keeps multibyte characters whole', () => {
  const seen = [];
  const reader = new LineReader((line) => seen.push(line));
  const bytes = Buffer.from('{"a":"é"}\n{"b":2}\n');
  reader.push(bytes.subarray(0, 7));
  reader.push(bytes.subarray(7, 9));
  reader.push(bytes.subarray(9));
  assert.deepStrictEqual(seen, ['{"a":"é"}', '{"b":2}']);
});

test('line reader skips blank lines and reports an oversized line once', () => {
  const seen = [];
  const overflow = [];
  const reader = new LineReader((line) => seen.push(line), 10, () => overflow.push(true));
  reader.push(Buffer.from('\n\nabc\n'));
  reader.push(Buffer.from('x'.repeat(30)));
  reader.push(Buffer.from('yyy\nok\n'));
  assert.deepStrictEqual(seen, ['abc', 'ok']);
  assert.strictEqual(overflow.length, 1);
});

test('connection matches responses to requests', async () => {
  const sent = [];
  const connection = new Connection((line) => sent.push(JSON.parse(line)));
  const pending = connection.request('ping', { n: 1 });
  assert.strictEqual(sent[0].method, 'ping');
  connection.receive({ jsonrpc: '2.0', id: sent[0].id, result: { ok: true } });
  assert.deepStrictEqual(await pending, { ok: true });
});

test('connection rejects on an error response and on close', async () => {
  const sent = [];
  const connection = new Connection((line) => sent.push(JSON.parse(line)));
  const failing = connection.request('a');
  connection.receive({ id: sent[0].id, error: { code: -32602, message: 'bad' } });
  await assert.rejects(failing, /bad/);
  const hanging = connection.request('b');
  connection.close(new Error('gone'));
  await assert.rejects(hanging, /gone/);
  await assert.rejects(connection.request('c'), /gone/);
});

test('connection routes notifications and answers requests, unknown methods get -32601', async () => {
  const sent = [];
  const notes = [];
  const connection = new Connection((line) => sent.push(JSON.parse(line)));
  connection.onNotification('session/update', (params) => notes.push(params));
  connection.onRequest('echo', async (params) => ({ got: params }));
  connection.receive({ method: 'session/update', params: { n: 1 } });
  connection.receive({ method: 'echo', id: 7, params: { v: 2 } });
  connection.receive({ method: 'nope', id: 8 });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepStrictEqual(notes, [{ n: 1 }]);
  const byId = (id) => sent.find((message) => message.id === id);
  assert.deepStrictEqual(byId(7).result, { got: { v: 2 } });
  assert.strictEqual(byId(8).error.code, -32601);
});

test('a throwing request handler answers with an internal error', async () => {
  const sent = [];
  const connection = new Connection((line) => sent.push(JSON.parse(line)));
  connection.onRequest('boom', async () => {
    throw new Error('exploded');
  });
  connection.receive({ method: 'boom', id: 1 });
  await new Promise((resolve) => setImmediate(resolve));
  assert.strictEqual(sent[0].error.code, -32603);
  assert.match(sent[0].error.message, /exploded/);
});
