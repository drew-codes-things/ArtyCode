'use strict';

function trustedSetting(inspected, fallback) {
  if (!inspected) return fallback;
  if (inspected.globalValue !== undefined) return inspected.globalValue;
  return inspected.defaultValue !== undefined ? inspected.defaultValue : fallback;
}

module.exports = { trustedSetting };
