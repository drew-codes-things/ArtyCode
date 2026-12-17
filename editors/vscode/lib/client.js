'use strict';
const { LineReader, Connection } = require('./rpc');
const { CANCELLED } = require('./view');

const PROTOCOL_VERSION = 1;
const KILL_GRACE_MS = 1500;

class AcpClient {
  constructor({ command, args, cwd, spawn, onUpdate, onPermission, onError, onExit }) {
    this.command = command;
    this.args = args;
    this.cwd = cwd;
    this.spawn = spawn;
    this.onUpdate = onUpdate;
    this.onPermission = onPermission;
    this.onError = onError;
    this.onExit = onExit;
    this.child = null;
    this.connection = null;
    this.sessionId = null;
    this.disposed = false;
  }

  async start() {
    const child = this.launch();
    this.child = child;
    this.connection = new Connection((line) => this.writeLine(line));
    this.connection.onNotification('session/update', (params) => this.handleUpdate(params));
    this.connection.onRequest('session/request_permission', (params) => this.handlePermission(params));
    const reader = new LineReader(
      (line) => this.receiveLine(line),
      undefined,
      () => this.onError('ArtyCode sent a message that was too large and it was skipped.')
    );
    child.stdout.on('data', (chunk) => reader.push(chunk));
    child.stderr.on('data', () => {});
    child.on('exit', (code, signal) => this.handleExit(code, signal));
    await this.spawned(child);
    await this.connection.request('initialize', { protocolVersion: PROTOCOL_VERSION, clientCapabilities: {} });
    const created = await this.connection.request('session/new', { cwd: this.cwd, mcpServers: [] });
    this.sessionId = created.sessionId;
  }

  launch() {
    return this.spawn(this.command, this.args, {
      cwd: this.cwd,
      shell: false,
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    });
  }

  spawned(child) {
    return new Promise((resolve, reject) => {
      child.once('spawn', resolve);
      child.once('error', (error) => {
        const message =
          error.code === 'ENOENT'
            ? `Arty for VS Code could not start "${this.command}": program not found. Install ArtyCode or set the arty-cli path in the Arty settings.`
            : `Arty for VS Code could not start "${this.command}": ${error.message}`;
        this.onError(message);
        reject(new Error(error.code === 'ENOENT' ? `${this.command} not found` : error.message));
      });
    });
  }

  writeLine(line) {
    if (this.child && this.child.stdin.writable) this.child.stdin.write(line);
  }

  receiveLine(line) {
    try {
      this.connection.receive(JSON.parse(line));
    } catch (error) {
      this.onError(`ArtyCode sent something that is not protocol JSON: ${error.message}`);
    }
  }

  handleUpdate(params) {
    if (params && params.sessionId === this.sessionId) this.onUpdate(params.update);
  }

  async handlePermission(params) {
    try {
      const outcome = await this.onPermission(params);
      return { outcome: outcome || CANCELLED };
    } catch (error) {
      this.onError(`The permission question failed and was answered as no: ${error.message}`);
      return { outcome: CANCELLED };
    }
  }

  handleExit(code, signal) {
    const failure = new Error(this.disposed ? 'ArtyCode was stopped' : `ArtyCode ended (${signal || code})`);
    if (this.connection) this.connection.close(failure);
    if (!this.disposed) this.onExit(code, signal);
  }

  async prompt(text) {
    if (!this.sessionId) throw new Error('no ArtyCode session is open');
    const result = await this.connection.request('session/prompt', {
      sessionId: this.sessionId,
      prompt: [{ type: 'text', text }],
    });
    return result.stopReason;
  }

  cancel() {
    if (this.sessionId && this.connection) this.connection.notify('session/cancel', { sessionId: this.sessionId });
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    const child = this.child;
    if (this.connection) this.connection.close(new Error('ArtyCode was stopped'));
    if (!child || child.exitCode !== null) return;
    child.kill('SIGTERM');
    const timer = setTimeout(() => child.kill('SIGKILL'), KILL_GRACE_MS);
    timer.unref();
    child.once('exit', () => clearTimeout(timer));
  }
}

module.exports = { AcpClient };
