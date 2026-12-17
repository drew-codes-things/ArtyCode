'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const { resolveProgram } = require('../lib/program');

const WINDOWS_EXE = path.win32.join('C:\\Users\\u\\AppData\\Local', 'arty-cli', 'venv', 'Scripts', 'arty-cli.exe');

function windows(existing, env = {}) {
  return (setting) =>
    resolveProgram({
      setting,
      platform: 'win32',
      env: { LOCALAPPDATA: 'C:\\Users\\u\\AppData\\Local', ...env },
      exists: (file) => existing.includes(file),
      join: path.win32.join,
      delimiter: ';',
    });
}

test('on Linux and macOS the setting is used as it is', () => {
  const found = resolveProgram({ setting: 'arty-cli', platform: 'linux', env: {}, exists: () => false, join: path.join, delimiter: ':' });
  assert.strictEqual(found, 'arty-cli');
});

test('on Windows the default resolves to the installed exe, not the cmd shim', () => {
  assert.strictEqual(windows([WINDOWS_EXE])('arty-cli'), WINDOWS_EXE);
});

test('on Windows ARTY_CLI_HOME moves the install folder', () => {
  const custom = path.win32.join('D:\\arty', 'venv', 'Scripts', 'arty-cli.exe');
  assert.strictEqual(windows([custom], { ARTY_CLI_HOME: 'D:\\arty' })('arty-cli'), custom);
});

test('on Windows an exe found on the PATH is used', () => {
  const onPath = path.win32.join('E:\\tools', 'arty-cli.exe');
  assert.strictEqual(windows([onPath], { PATH: 'C:\\x;E:\\tools' })('arty-cli'), onPath);
});

test('on Windows a missing program or a cmd/bat setting is a clear error', () => {
  assert.throws(() => windows([])('arty-cli'), /arty-cli\.exe/);
  assert.throws(() => windows([])('C:\\bin\\arty-cli.cmd'), /\.cmd/);
  assert.throws(() => windows([])('C:\\bin\\x.bat'), /\.cmd/);
});

test('on Windows an explicit exe path is kept', () => {
  assert.strictEqual(windows([])('C:\\bin\\arty-cli.exe'), 'C:\\bin\\arty-cli.exe');
});
