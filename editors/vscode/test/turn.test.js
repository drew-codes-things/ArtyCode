'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { ChatEpoch, runTurn } = require('../lib/turn');

function ui() {
  const calls = [];
  return { calls, notice: (t) => calls.push(['notice', t]), endTurn: () => calls.push(['end']), setBusy: (v) => calls.push(['busy', v]) };
}

test('a turn of the current chat reports, ends and unlocks', async () => {
  const epoch = new ChatEpoch();
  const view = ui();
  await runTurn({ epoch, getClient: async () => ({ prompt: async () => 'cancelled' }), content: 'x', ui: view });
  assert.deepStrictEqual(view.calls, [['busy', true], ['notice', 'Stopped.'], ['end'], ['busy', false]]);
});

test('a turn finishing after New chat does not touch the new chat', async () => {
  const epoch = new ChatEpoch();
  const view = ui();
  let finish;
  const running = runTurn({ epoch, getClient: async () => ({ prompt: () => new Promise((resolve) => (finish = resolve)) }), content: 'x', ui: view });
  await new Promise((resolve) => setImmediate(resolve));
  epoch.next();
  view.calls.length = 0;
  finish('cancelled');
  await running;
  assert.deepStrictEqual(view.calls, []);
});

test('a failure from an old chat is not shown in the new one', async () => {
  const epoch = new ChatEpoch();
  const view = ui();
  const running = runTurn({ epoch, getClient: async () => ({ prompt: async () => { epoch.next(); throw new Error('ArtyCode was stopped'); } }), content: 'x', ui: view });
  await running;
  assert.ok(!view.calls.some(([kind]) => kind === 'notice'));
  assert.ok(!view.calls.some(([kind, value]) => kind === 'busy' && value === false));
});

test('a failure in the current chat is shown', async () => {
  const epoch = new ChatEpoch();
  const view = ui();
  await runTurn({ epoch, getClient: async () => { throw new Error('nope'); }, content: 'x', ui: view });
  assert.deepStrictEqual(view.calls.filter(([k]) => k === 'notice'), [['notice', 'nope']]);
});
