'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { TextStore } = require('../lib/texts');

test('texts are served until released or cleared', () => {
  const store = new TextStore();
  store.set('a', 'one');
  store.set('b', 'two');
  store.set('c', 'three');
  assert.strictEqual(store.get('a'), 'one');
  store.release(['a', 'b']);
  assert.strictEqual(store.get('a'), '');
  assert.strictEqual(store.get('c'), 'three');
  store.clear();
  assert.strictEqual(store.size, 0);
});
