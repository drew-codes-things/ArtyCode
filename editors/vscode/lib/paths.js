'use strict';
const fs = require('node:fs');
const path = require('node:path');

function nearestExisting(target) {
  let probe = target;
  const rest = [];
  while (!fs.existsSync(probe)) {
    const parent = path.dirname(probe);
    if (parent === probe) break;
    rest.unshift(path.basename(probe));
    probe = parent;
  }
  return path.join(fs.realpathSync(probe), ...rest);
}

function isInside(root, target) {
  const relative = path.relative(root, target);
  return relative === '' || (!relative.startsWith('..') && !path.isAbsolute(relative));
}

function confinePath(root, candidate) {
  if (typeof candidate !== 'string' || candidate === '' || candidate.includes('\0')) {
    throw new Error('not a usable path');
  }
  const realRoot = fs.realpathSync(root);
  const resolved = nearestExisting(path.resolve(realRoot, candidate));
  if (!isInside(realRoot, resolved)) throw new Error(`path is outside the working folder: ${candidate}`);
  return resolved;
}

module.exports = { confinePath };
