'use strict';

const DEFAULT_NAME = 'arty-cli';
const WINDOWS_SHIM = /\.(cmd|bat)$/i;
const WINDOWS_EXE = 'arty-cli.exe';

function installedExe({ env, join }) {
  const home = env.ARTY_CLI_HOME || (env.LOCALAPPDATA ? join(env.LOCALAPPDATA, 'arty-cli') : null);
  return home ? join(home, 'venv', 'Scripts', WINDOWS_EXE) : null;
}

function exeOnPath({ env, exists, join, delimiter }) {
  const folders = String(env.PATH || env.Path || '').split(delimiter).filter((folder) => folder);
  return folders.map((folder) => join(folder, WINDOWS_EXE)).find((file) => exists(file)) || null;
}

function resolveWindows(options) {
  const { setting, exists } = options;
  if (WINDOWS_SHIM.test(setting)) {
    throw new Error(`"${setting}" is a .cmd or .bat shim, which VS Code cannot start safely. Set arty.cliPath to arty-cli.exe inside the ArtyCode venv\\Scripts folder.`);
  }
  if (setting !== DEFAULT_NAME) return setting;
  const installed = installedExe(options);
  if (installed && exists(installed)) return installed;
  const found = exeOnPath(options);
  if (found) return found;
  throw new Error(`Could not find ${WINDOWS_EXE}. Install ArtyCode (install.ps1) or set arty.cliPath to the full path of ${WINDOWS_EXE}.`);
}

function resolveProgram(options) {
  return options.platform === 'win32' ? resolveWindows(options) : options.setting;
}

module.exports = { resolveProgram, DEFAULT_NAME };
