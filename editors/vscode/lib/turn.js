'use strict';

class ChatEpoch {
  constructor() {
    this.value = 0;
  }

  next() {
    this.value += 1;
    return this.value;
  }

  isCurrent(value) {
    return value === this.value;
  }
}

async function runTurn({ epoch, getClient, content, ui }) {
  const mine = epoch.value;
  ui.setBusy(true);
  try {
    const client = await getClient();
    const stop = await client.prompt(content);
    if (stop === 'cancelled' && epoch.isCurrent(mine)) ui.notice('Stopped.');
  } catch (error) {
    if (epoch.isCurrent(mine)) ui.notice(error.message);
  } finally {
    if (epoch.isCurrent(mine)) {
      ui.endTurn();
      ui.setBusy(false);
    }
  }
}

module.exports = { ChatEpoch, runTurn };
