'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { trustedSetting } = require('../lib/settings');

test('only the user value counts, a workspace value is ignored', () => {
  const inspected = { defaultValue: 'arty-cli', globalValue: '/opt/arty-cli', workspaceValue: './evil', workspaceFolderValue: './evil2' };
  assert.strictEqual(trustedSetting(inspected, 'arty-cli'), '/opt/arty-cli');
});

test('with no user value the default wins over any workspace value', () => {
  assert.deepStrictEqual(trustedSetting({ defaultValue: [], workspaceValue: ['--permission-mode', 'allow-all'] }, []), []);
  assert.strictEqual(trustedSetting(undefined, 'x'), 'x');
});
