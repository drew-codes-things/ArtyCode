'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { confinePath } = require('../lib/paths');

function makeTree() {
  const base = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'arty-paths-'));
  const root = path.join(base, 'work');
  const outside = path.join(base, 'outside');
  fs.mkdirSync(root);
  fs.mkdirSync(outside);
  fs.writeFileSync(path.join(root, 'a.txt'), 'a');
  fs.writeFileSync(path.join(outside, 'secret.txt'), 's');
  return { base, root, outside };
}

test('paths inside the folder pass, existing or not', () => {
  const { base, root } = makeTree();
  assert.strictEqual(confinePath(root, path.join(root, 'a.txt')), fs.realpathSync(path.join(root, 'a.txt')));
  assert.strictEqual(confinePath(root, 'new/dir/b.txt'), path.join(fs.realpathSync(root), 'new', 'dir', 'b.txt'));
  fs.rmSync(base, { recursive: true });
});

test('dot-dot and absolute paths outside are refused', () => {
  const { base, root, outside } = makeTree();
  assert.throws(() => confinePath(root, '../outside/secret.txt'), /outside/);
  assert.throws(() => confinePath(root, path.join(outside, 'secret.txt')), /outside/);
  assert.throws(() => confinePath(root, path.join(root, '..', 'work-evil', 'x')), /outside/);
  fs.rmSync(base, { recursive: true });
});

test('a link that leads out of the folder is refused', () => {
  const { base, root, outside } = makeTree();
  fs.symlinkSync(outside, path.join(root, 'link'));
  assert.throws(() => confinePath(root, 'link/secret.txt'), /outside/);
  assert.throws(() => confinePath(root, 'link/new.txt'), /outside/);
  fs.rmSync(base, { recursive: true });
});

test('empty, non-text and NUL paths are refused', () => {
  const { base, root } = makeTree();
  assert.throws(() => confinePath(root, ''), /path/);
  assert.throws(() => confinePath(root, 5), /path/);
  assert.throws(() => confinePath(root, 'a\0b'), /path/);
  fs.rmSync(base, { recursive: true });
});
