'use strict';
const { StringDecoder } = require('node:string_decoder');

const JSONRPC_VERSION = '2.0';
const MAX_LINE_CHARS = 8 * 1024 * 1024;
const METHOD_NOT_FOUND = -32601;
const INTERNAL_ERROR = -32603;

function encode(message) {
  return JSON.stringify({ jsonrpc: JSONRPC_VERSION, ...message }) + '\n';
}

class LineReader {
  constructor(onLine, maxChars = MAX_LINE_CHARS, onOverflow = () => {}) {
    this.onLine = onLine;
    this.maxChars = maxChars;
    this.onOverflow = onOverflow;
    this.decoder = new StringDecoder('utf8');
    this.buffer = '';
    this.skipping = false;
  }

  push(chunk) {
    const pieces = this.decoder.write(chunk).split('\n');
    const last = pieces.pop();
    for (const piece of pieces) {
      this.finishLine(this.buffer + piece);
      this.buffer = '';
    }
    this.buffer += last;
    if (this.buffer.length > this.maxChars) {
      this.buffer = '';
      if (!this.skipping) this.onOverflow();
      this.skipping = true;
    }
  }

  finishLine(line) {
    if (this.skipping) {
      this.skipping = false;
      return;
    }
    if (line.trim() !== '') this.onLine(line);
  }
}

class Connection {
  constructor(write) {
    this.write = write;
    this.nextId = 1;
    this.pending = new Map();
    this.requestHandlers = new Map();
    this.notificationHandlers = new Map();
    this.closedWith = null;
  }

  onRequest(method, handler) {
    this.requestHandlers.set(method, handler);
  }

  onNotification(method, handler) {
    this.notificationHandlers.set(method, handler);
  }

  request(method, params) {
    if (this.closedWith) return Promise.reject(this.closedWith);
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.write(encode({ id, method, params }));
    });
  }

  notify(method, params) {
    if (this.closedWith) return;
    this.write(encode({ method, params }));
  }

  receive(message) {
    if (message === null || typeof message !== 'object') return;
    if (typeof message.method === 'string') {
      if (message.id === undefined) this.dispatchNotification(message);
      else this.dispatchRequest(message);
      return;
    }
    this.settle(message);
  }

  settle(message) {
    const waiting = this.pending.get(message.id);
    if (!waiting) return;
    this.pending.delete(message.id);
    if (message.error) waiting.reject(new Error(message.error.message || 'request failed'));
    else waiting.resolve(message.result);
  }

  dispatchNotification(message) {
    const handler = this.notificationHandlers.get(message.method);
    if (handler) handler(message.params);
  }

  dispatchRequest(message) {
    const handler = this.requestHandlers.get(message.method);
    if (!handler) {
      this.reply(message.id, { error: { code: METHOD_NOT_FOUND, message: `method not supported: ${message.method}` } });
      return;
    }
    Promise.resolve()
      .then(() => handler(message.params))
      .then(
        (result) => this.reply(message.id, { result: result === undefined ? {} : result }),
        (error) => this.reply(message.id, { error: { code: INTERNAL_ERROR, message: String(error && error.message) } })
      );
  }

  reply(id, body) {
    if (this.closedWith) return;
    this.write(encode({ id, ...body }));
  }

  close(error) {
    this.closedWith = error;
    for (const waiting of this.pending.values()) waiting.reject(error);
    this.pending.clear();
  }
}

module.exports = { LineReader, Connection, encode, MAX_LINE_CHARS };
