'use strict';

const DEFAULT_NAME = 'arty-cli';
const WINDOWS_SHIM = /\.(cmd|bat)$/i;
const WINDOWS_EXE = 'arty-cli.exe';
const HAS_EXTENSION = /\.[A-Za-z0-9]+$/;
const PATH_SEPARATOR = /[\\/]/;

function installedExe({ env, join }) {
  const home = env.ARTY_CLI_HOME || (env.LOCALAPPDATA ? join(env.LOCALAPPDATA, 'arty-cli') : null);
  return home ? join(home, 'venv', 'Scripts', WINDOWS_EXE) : null;
}

function absolutePathFolders({ env, delimiter, isAbsolute }) {
  const folders = String(env.PATH || env.Path || '').split(delimiter);
  return folders.filter((folder) => folder && isAbsolute(folder));
}

function findOnPath(options, fileName) {
  const { exists, join } = options;
  return absolutePathFolders(options).map((folder) => join(folder, fileName)).find((file) => exists(file)) || null;
}

function windowsFileName(name) {
  return HAS_EXTENSION.test(name) ? name : `${name}.exe`;
}

function notFound(setting, isWindows) {
  const target = isWindows && setting === DEFAULT_NAME ? WINDOWS_EXE : setting;
  return new Error(`Could not find ${target}: not found in the ArtyCode install or on the PATH. Install ArtyCode or set arty.cliPath to its full path.`);
}

function refuseShim(setting) {
  if (WINDOWS_SHIM.test(setting)) {
    throw new Error(`"${setting}" is a .cmd or .bat shim, which VS Code cannot start safely. Set arty.cliPath to arty-cli.exe inside the ArtyCode venv\\Scripts folder.`);
  }
}

function resolveProgram(options) {
  const { setting, platform, exists, isAbsolute } = options;
  const isWindows = platform === 'win32';
  if (isWindows) refuseShim(setting);
  if (isAbsolute(setting)) return setting;
  if (PATH_SEPARATOR.test(setting)) throw new Error(`"${setting}" is a relative path. Set arty.cliPath to a full path or a bare program name.`);
  if (isWindows && setting === DEFAULT_NAME) {
    const installed = installedExe(options);
    if (installed && exists(installed)) return installed;
  }
  const found = findOnPath(options, isWindows ? windowsFileName(setting) : setting);
  if (!found) throw notFound(setting, isWindows);
  return found;
}

module.exports = { resolveProgram, DEFAULT_NAME };
