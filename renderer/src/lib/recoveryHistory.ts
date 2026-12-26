import type { Message } from '../types';
import { buildGuidanceTranscriptParts } from './conversationGuidance.ts';

const MAX_MESSAGES = 16;
const MAX_MESSAGE_CHARS = 4_000;
const MAX_HISTORY_CHARS = 16_000;

function assistantText(message: Message): string {
  if (message.role !== 'assistant') return '';

  const meta = message.meta;
  if (meta?.failed || meta?.operationalError ||
      (meta?.chunks !== undefined && meta.finishedAt === undefined) ||
      meta?.tools?.some((tool) => tool.awaitingApproval || tool.status === 'pending' || tool.status === 'running')) return '';

  // Some providers and legacy imports expose internal channels inline in assistant text.
  return message.content
    .replace(/<(think|thinking|analysis|tool_calls?|tool_result|tool_response)(?:[ \t]+[^>\r\n]*)?>[\s\S]*?(?:<\/\1[ \t]*>|$)/gi, '')
    .replace(/(?:^|\r?\n)[ \t]*(?:\[TOOL_CALLS\]|<\|tool_calls?_start\|>)[\s\S]*$/, '');
}

interface RecoveryPart {
  role: 'user' | 'assistant';
  content: string;
  at: number;
}

/** Preserve accepted corrections even when the reply itself failed before a text checkpoint. */
function recoveryParts(message: Message): RecoveryPart[] {
  const at = message.meta?.createdAt ?? 0;
  if (message.role === 'user') return [{ role: 'user', content: message.content, at }];
  if (message.role !== 'assistant') return [];
  const parts = buildGuidanceTranscriptParts(assistantText(message), [], message.meta?.voiceGuidance, message.meta?.typedGuidance);
  const visible: RecoveryPart[] = [];
  for (const part of parts) {
    if (part.kind === 'text') {
      const previous = visible.at(-1);
      if (previous?.role === 'assistant') previous.content += part.text;
      else visible.push({ role: 'assistant', content: part.text, at });
    } else if ((part.kind === 'typed' || part.kind === 'voice') && part.guidance.status === 'delivered') {
      visible.push({ role: 'user', content: part.guidance.text, at: part.guidance.at });
    }
  }
  return visible;
}

export function recoveryCheckpointText(message: Message): string {
  return message.role === 'user' ? message.content.trim() : assistantText(message).trim();
}

/** A failed reply can have a delivered instruction even when it has no recoverable prose. */
export function recoveryCheckpoint(message: Message) {
  const text = recoveryCheckpointText(message);
  if (text) return { id: message.id, role: message.role, text };
  if (!message.meta?.typedGuidance?.length && !message.meta?.voiceGuidance?.length) return null;
  const correction = recoveryParts(message).at(-1);
  return correction?.role === 'user' ? { id: message.id, role: correction.role, text: correction.content } : null;
}

function clipText(content: string, limit: number): string {
  if (content.length <= limit) return content;
  if (limit <= 3) return '';
  // Preserve both the opening description and the latest instruction in a long message.
  const head = Math.floor((limit - 3) / 2);
  const tail = limit - 3 - head;
  return `${content.slice(0, head).replace(/[\uD800-\uDBFF]$/, '')}\n…\n${content.slice(-tail).replace(/^[\uDC00-\uDFFF]/, '')}`;
}

/** Copy visible prose through an inclusive checkpoint into a fresh conversation. */
export function prepareRecoveryHistory(messages: readonly Message[], throughMessageId?: string): Message[] {
  const cutoff = throughMessageId === undefined
    ? messages.length - 1
    : messages.findIndex((message) => message.id === throughMessageId);
  const recovered: Message[] = [];
  let remaining = MAX_HISTORY_CHARS;

  for (let index = cutoff; index >= 0 && remaining > 0 && recovered.length < MAX_MESSAGES; index--) {
    const parts = recoveryParts(messages[index]);
    for (let cursor = parts.length - 1; cursor >= 0 && remaining > 0 && recovered.length < MAX_MESSAGES; cursor--) {
      const part = parts[cursor];
      const content = clipText(part.content.trim(), Math.min(remaining, MAX_MESSAGE_CHARS));
      if (!content) continue;
      // Explicit fields and fresh IDs prevent tool, reasoning, or attachment identities carrying over.
      recovered.push({ id: crypto.randomUUID(), role: part.role, content, meta: { createdAt: part.at } });
      remaining -= content.length;
    }
  }

  recovered.reverse();
  const firstUser = recovered.findIndex((message) => message.role === 'user');
  return firstUser < 0 ? [] : recovered.slice(firstUser);
}
