'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { AttachmentList, decideAskSend, lineRangeOf, pick, versionOf, labelOf } = require('../lib/attachments');

const whole = 'a\nb\nc\nd\n';
const picked = (overrides = {}) => pick({ path: 'src/app.py', startLine: 2, endLine: 3, pickedText: 'b\nc', wholeText: whole, ...overrides });

test('the version is the first twelve hex digits of the sha256 of the whole file', () => {
  assert.strictEqual(versionOf('a\n'), '87428fc522803d31065e7bce3cf03fe475096631e5e07bbd7a0fde60c4cf25c7'.slice(0, 12));
});

test('a pick records the range, the text and the version of the file at that moment', () => {
  assert.deepStrictEqual(picked(), { path: 'src/app.py', start: 2, end: 3, text: 'b\nc', version: versionOf(whole) });
});

test('a pick without a folder path, with a bad range or with nothing selected is refused', () => {
  assert.throws(() => picked({ path: '' }), /inside the open folder/);
  assert.throws(() => picked({ startLine: 0 }), /usable line range/);
  assert.throws(() => picked({ startLine: 5, endLine: 4 }), /usable line range/);
  assert.throws(() => picked({ pickedText: '' }), /Nothing is selected/);
  assert.throws(() => picked({ pickedText: 'x'.repeat(200001) }), /too large/);
});

test('chips name the file and the lines and show the first lines of the text', () => {
  const list = new AttachmentList();
  list.add(picked());
  list.add(picked({ startLine: 4, endLine: 4, pickedText: 'd' }));
  assert.deepStrictEqual(list.chips().map((chip) => chip.label), ['src/app.py lines 2-3', 'src/app.py line 4']);
  assert.strictEqual(list.chips()[0].preview, 'b\nc');
});

test('a chip can be removed before sending and only that one goes', () => {
  const list = new AttachmentList();
  const first = list.add(picked());
  list.add(picked({ startLine: 4, endLine: 4, pickedText: 'd' }));
  list.remove(first);
  assert.strictEqual(list.size, 1);
  assert.strictEqual(list.chips()[0].label, 'src/app.py line 4');
});

test('the prompt carries the text first, then one resource block per attachment with the version', () => {
  const list = new AttachmentList();
  list.add(picked());
  const blocks = list.blocks('explain this', (file) => `file:///work/${file}`);
  assert.deepStrictEqual(blocks, [
    { type: 'text', text: 'explain this' },
    { type: 'resource', resource: { uri: 'file:///work/src/app.py#L2-3', text: 'b\nc', _meta: { arty: { version: versionOf(whole) } } } },
  ]);
});

test('with nothing attached the prompt is only the text', () => {
  assert.deepStrictEqual(new AttachmentList().blocks('hi', () => ''), [{ type: 'text', text: 'hi' }]);
});

test('clear empties the list', () => {
  const list = new AttachmentList();
  list.add(picked());
  list.clear();
  assert.strictEqual(list.size, 0);
  assert.strictEqual(labelOf({ path: 'a', start: 1, end: 1 }), 'a line 1');
});

test('an empty selection means the cursor line, and a selection ending at the start of a line stops on the line before', () => {
  assert.deepStrictEqual(lineRangeOf({ startLine: 4, startCharacter: 2, endLine: 4, endCharacter: 2, isEmpty: true }), { start: 5, end: 5 });
  assert.deepStrictEqual(lineRangeOf({ startLine: 4, startCharacter: 2, endLine: 7, endCharacter: 3, isEmpty: false }), { start: 5, end: 8 });
  assert.deepStrictEqual(lineRangeOf({ startLine: 4, startCharacter: 0, endLine: 7, endCharacter: 0, isEmpty: false }), { start: 5, end: 7 });
  assert.deepStrictEqual(lineRangeOf({ startLine: 4, startCharacter: 1, endLine: 4, endCharacter: 6, isEmpty: false }), { start: 5, end: 5 });
});

test('the version ignores a byte order mark and the style of line endings, and matches the program', () => {
  for (const whole of ['a\nb\n', '\ufeffa\nb\n', 'a\r\nb\r\n', '\ufeffa\r\nb\r\n', 'a\rb\r']) {
    assert.strictEqual(versionOf(whole), '911169ddaaf1');
  }
});

test('a question is sent only when there is one and nothing is running, and a busy refusal is named', () => {
  assert.strictEqual(decideAskSend({ busy: false, question: ' explain ' }), 'send');
  assert.strictEqual(decideAskSend({ busy: true, question: 'explain' }), 'busy');
  assert.strictEqual(decideAskSend({ busy: false, question: '   ' }), 'keep');
  assert.strictEqual(decideAskSend({ busy: true, question: undefined }), 'keep');
});
