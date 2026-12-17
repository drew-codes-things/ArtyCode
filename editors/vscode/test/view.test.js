'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { escapeHtml, cleanText, toPanelMessage, diffOf, outcomeFor, CANCELLED } = require('../lib/view');

test('escapeHtml escapes every markup character', () => {
  assert.strictEqual(escapeHtml('<img src=x onerror="a()">&\'`'), '&lt;img src=x onerror=&quot;a()&quot;&gt;&amp;&#39;&#96;');
});

test('cleanText removes control characters but keeps newlines and tabs', () => {
  assert.strictEqual(cleanText('a\u001b[31mb\u0000\nc\td'), 'a[31mb\nc\td');
  assert.strictEqual(cleanText(42), '');
});

test('message chunks, thoughts, tools and plans become panel messages', () => {
  assert.deepStrictEqual(toPanelMessage({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'hi' } }), { type: 'agent', text: 'hi' });
  assert.deepStrictEqual(toPanelMessage({ sessionUpdate: 'agent_thought_chunk', content: { type: 'text', text: 'hm' } }), { type: 'thought', text: 'hm' });
  assert.deepStrictEqual(
    toPanelMessage({ sessionUpdate: 'tool_call', toolCallId: 't', title: 'Edit', kind: 'edit', status: 'pending' }),
    { type: 'tool', id: 't', title: 'Edit', kind: 'edit', status: 'pending', output: '' }
  );
  const done = toPanelMessage({
    sessionUpdate: 'tool_call_update',
    toolCallId: 't',
    status: 'completed',
    content: [{ type: 'content', content: { type: 'text', text: 'ok' } }],
  });
  assert.strictEqual(done.status, 'completed');
  assert.strictEqual(done.output, 'ok');
  assert.deepStrictEqual(toPanelMessage({ sessionUpdate: 'plan', entries: [{ content: 'a', status: 'pending' }, 'junk'] }), {
    type: 'plan',
    entries: [{ text: 'a', status: 'pending' }],
  });
});

test('unknown or malformed updates give nothing', () => {
  assert.strictEqual(toPanelMessage({ sessionUpdate: 'surprise' }), null);
  assert.strictEqual(toPanelMessage(null), null);
  assert.strictEqual(toPanelMessage({ sessionUpdate: 'agent_message_chunk', content: 3 }), null);
});

test('diffOf finds the first diff and nothing else', () => {
  const diff = { type: 'diff', path: '/w/a', oldText: null, newText: 'x' };
  assert.deepStrictEqual(diffOf({ content: [{ type: 'content' }, diff] }), diff);
  assert.strictEqual(diffOf({ content: [] }), null);
  assert.strictEqual(diffOf({}), null);
  assert.strictEqual(diffOf({ content: [{ type: 'diff', path: 5, newText: 'x' }] }), null);
});

test('outcomeFor selects a known option and defaults to cancelled', () => {
  const options = [{ optionId: 'allow', name: 'Allow' }, { optionId: 'reject', name: 'Reject' }];
  assert.deepStrictEqual(outcomeFor(options, 'Allow'), { outcome: 'selected', optionId: 'allow' });
  assert.deepStrictEqual(outcomeFor(options, undefined), CANCELLED);
  assert.deepStrictEqual(outcomeFor(options, 'Something else'), CANCELLED);
  assert.deepStrictEqual(outcomeFor(undefined, 'Allow'), CANCELLED);
});
