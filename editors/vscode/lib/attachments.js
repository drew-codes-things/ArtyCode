'use strict';
const crypto = require('node:crypto');

const VERSION_LENGTH = 12;
const MAX_PICKED_CHARS = 200000;

const BYTE_ORDER_MARK = /^\ufeff/;
const LINE_BREAKS = /\r\n|\r/g;

function versionOf(wholeText) {
  const plain = wholeText.replace(BYTE_ORDER_MARK, '').replace(LINE_BREAKS, '\n');
  return crypto.createHash('sha256').update(plain, 'utf8').digest('hex').slice(0, VERSION_LENGTH);
}

function decideAskSend({ busy, question }) {
  if (typeof question !== 'string' || !question.trim()) return 'keep';
  return busy ? 'busy' : 'send';
}

function labelOf(attachment) {
  const where = attachment.start === attachment.end ? `line ${attachment.start}` : `lines ${attachment.start}-${attachment.end}`;
  return `${attachment.path} ${where}`;
}

function pick({ path, startLine, endLine, pickedText, wholeText }) {
  if (typeof path !== 'string' || !path) throw new Error('The file is not inside the open folder.');
  if (!Number.isInteger(startLine) || !Number.isInteger(endLine) || startLine < 1 || endLine < startLine) {
    throw new Error('That is not a usable line range.');
  }
  if (typeof pickedText !== 'string' || pickedText.length === 0) throw new Error('Nothing is selected.');
  if (pickedText.length > MAX_PICKED_CHARS) throw new Error('The selection is too large to attach.');
  return { path, start: startLine, end: endLine, text: pickedText, version: versionOf(wholeText) };
}

function lineRangeOf({ startLine, startCharacter, endLine, endCharacter, isEmpty }) {
  const first = startLine + 1;
  if (isEmpty) return { start: first, end: first };
  const endsAtLineStart = endCharacter === 0 && endLine > startLine;
  return { start: first, end: endsAtLineStart ? endLine : endLine + 1 };
}

class AttachmentList {
  constructor() {
    this.entries = [];
    this.counter = 0;
  }

  add(attachment) {
    this.counter += 1;
    this.entries.push({ id: this.counter, ...attachment });
    return this.counter;
  }

  remove(id) {
    this.entries = this.entries.filter((entry) => entry.id !== id);
  }

  clear() {
    this.entries = [];
  }

  get size() {
    return this.entries.length;
  }

  chips() {
    return this.entries.map((entry) => ({ id: entry.id, label: labelOf(entry), preview: entry.text.split('\n').slice(0, 3).join('\n') }));
  }

  blocks(text, uriFor) {
    const resources = this.entries.map((entry) => ({
      type: 'resource',
      resource: {
        uri: `${uriFor(entry.path)}#L${entry.start}-${entry.end}`,
        text: entry.text,
        _meta: { arty: { version: entry.version } },
      },
    }));
    return [{ type: 'text', text }, ...resources];
  }
}

module.exports = { AttachmentList, decideAskSend, lineRangeOf, pick, versionOf, labelOf };
