'use strict';
const crypto = require('node:crypto');
const { escapeHtml } = require('./view');

function makeNonce() {
  return crypto.randomBytes(16).toString('base64');
}

function panelHtml({ cspSource, scriptUri, styleUri, nonce }) {
  const policy = [
    "default-src 'none'",
    `style-src ${cspSource}`,
    `script-src 'nonce-${nonce}'`,
    "img-src 'none'",
    "connect-src 'none'",
    "form-action 'none'",
    "base-uri 'none'",
  ].join('; ');
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="${escapeHtml(policy)}">
<link rel="stylesheet" href="${escapeHtml(styleUri)}">
<title>ArtyCode</title>
</head>
<body>
<div id="log"></div>
<div id="chips"></div>
<form id="form">
<textarea id="input" rows="3" placeholder="Ask ArtyCode"></textarea>
<div><button id="send" type="submit">Send</button><button id="stop" type="button">Stop</button></div>
</form>
<script nonce="${escapeHtml(nonce)}" src="${escapeHtml(scriptUri)}"></script>
</body>
</html>
`;
}

module.exports = { panelHtml, makeNonce };
