'use strict';

class TextStore {
  constructor() {
    this.texts = new Map();
  }

  get size() {
    return this.texts.size;
  }

  set(key, text) {
    this.texts.set(key, text);
  }

  get(key) {
    return this.texts.get(key) || '';
  }

  release(keys) {
    for (const key of keys) this.texts.delete(key);
  }

  clear() {
    this.texts.clear();
  }
}

module.exports = { TextStore };
