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
      isAbsolute: path.win32.isAbsolute,
      delimiter: ';',
    });
}

function posix(existing, env, setting) {
  return resolveProgram({ setting, platform: 'linux', env, exists: (file) => existing.includes(file), join: path.posix.join, isAbsolute: path.posix.isAbsolute, delimiter: ':' });
}

test('on Linux a bare name is resolved against absolute PATH entries to an absolute path', () => {
  assert.strictEqual(posix(['/usr/bin/arty-cli'], { PATH: '/usr/bin:/bin' }, 'arty-cli'), '/usr/bin/arty-cli');
});

test('relative PATH entries are dropped, so a planted program in the workspace is never found', () => {
  assert.throws(() => posix(['./arty-cli', 'bin/arty-cli', '/arty-cli'], { PATH: '.:bin::' }, 'arty-cli'), /not found/);
  assert.strictEqual(posix(['bin/arty-cli', '/usr/bin/arty-cli'], { PATH: 'bin:/usr/bin' }, 'arty-cli'), '/usr/bin/arty-cli');
});

test('an absolute setting is kept and a relative path setting is refused', () => {
  assert.strictEqual(posix([], {}, '/opt/arty/arty-cli'), '/opt/arty/arty-cli');
  assert.throws(() => posix([], {}, './arty-cli'), /full path/);
  assert.throws(() => posix([], {}, 'tools/arty-cli'), /full path/);
});

test('on Windows a bare custom name is resolved on the absolute PATH, never the current folder', () => {
  const onPath = path.win32.join('E:\\tools', 'mine.exe');
  assert.strictEqual(windows([onPath, 'mine.exe', '.\\mine.exe'], { PATH: '.;E:\\tools' })('mine'), onPath);
  assert.throws(() => windows(['mine.exe'], { PATH: '.' })('mine.exe'), /not found/);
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
