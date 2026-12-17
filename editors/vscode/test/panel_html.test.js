'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const { panelHtml, makeNonce } = require('../lib/panel_html');

const html = panelHtml({ cspSource: 'vscode-resource:', scriptUri: 'vscode-resource:/p.js', styleUri: 'vscode-resource:/p.css', nonce: makeNonce() });

test('the page allows only a nonce script and no remote content', () => {
  assert.match(html, /default-src &#39;none&#39;/);
  assert.match(html, /script-src &#39;nonce-[A-Za-z0-9+\/=]+&#39;/);
  assert.doesNotMatch(html, /https?:\/\//);
  assert.doesNotMatch(html, /unsafe-inline|unsafe-eval/);
});

test('nonces differ between pages and the script tag carries one', () => {
  assert.notStrictEqual(makeNonce(), makeNonce());
  assert.match(html, /<script nonce="[^"]+" src=/);
});

test('the panel script never writes model text as markup', () => {
  const script = fs.readFileSync(path.join(__dirname, '..', 'media', 'panel.js'), 'utf8');
  assert.doesNotMatch(script, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(/);
});
