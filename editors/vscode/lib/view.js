'use strict';

const CANCELLED = { outcome: 'cancelled' };
const HTML_ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;', '`': '&#96;' };
const CONTROL_CHARACTERS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/g;

function escapeHtml(text) {
  return String(text).replace(/[&<>"'`]/g, (character) => HTML_ESCAPES[character]);
}

function cleanText(value) {
  return typeof value === 'string' ? value.replace(CONTROL_CHARACTERS, '') : '';
}

function textOf(block) {
  return block && block.type === 'text' ? cleanText(block.text) : null;
}

function outputOf(content) {
  if (!Array.isArray(content)) return '';
  return content
    .map((item) => (item && item.type === 'content' ? textOf(item.content) : null))
    .filter((text) => text)
    .join('\n');
}

function planEntries(entries) {
  if (!Array.isArray(entries)) return [];
  return entries
    .filter((entry) => entry && typeof entry === 'object')
    .map((entry) => ({ text: cleanText(entry.content), status: cleanText(entry.status) }));
}

function toolMessage(update) {
  return {
    type: 'tool',
    id: cleanText(update.toolCallId),
    title: cleanText(update.title),
    kind: cleanText(update.kind),
    status: cleanText(update.status),
    output: outputOf(update.content),
  };
}

function toPanelMessage(update) {
  if (!update || typeof update !== 'object') return null;
  switch (update.sessionUpdate) {
    case 'agent_message_chunk':
    case 'agent_thought_chunk': {
      const text = textOf(update.content);
      if (text === null) return null;
      return { type: update.sessionUpdate === 'agent_message_chunk' ? 'agent' : 'thought', text };
    }
    case 'tool_call':
    case 'tool_call_update':
      return toolMessage(update);
    case 'plan':
      return { type: 'plan', entries: planEntries(update.entries) };
    default:
      return null;
  }
}

function diffOf(toolCall) {
  const content = toolCall && toolCall.content;
  if (!Array.isArray(content)) return null;
  return (
    content.find(
      (item) => item && item.type === 'diff' && typeof item.path === 'string' && typeof item.newText === 'string'
    ) || null
  );
}

function outcomeFor(options, chosenName) {
  if (!Array.isArray(options) || typeof chosenName !== 'string') return CANCELLED;
  const found = options.find((option) => option && option.name === chosenName && typeof option.optionId === 'string');
  return found ? { outcome: 'selected', optionId: found.optionId } : CANCELLED;
}

module.exports = { escapeHtml, cleanText, toPanelMessage, diffOf, outcomeFor, CANCELLED };
