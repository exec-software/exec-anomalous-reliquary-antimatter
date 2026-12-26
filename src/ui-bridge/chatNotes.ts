import { CHAT_NOTES_IPC, MAX_CHAT_NOTE_BYTES, type ChatNote, type ChatNotesAPI, type SaveChatNoteResult } from '../api/chatNotes';
import { emitChatNoteChange, invoke, subscribe } from './transport';

type EncodedNote = Omit<ChatNote, 'markdown'> & { markdownBase64: string };
type EncodedSave = Omit<SaveChatNoteResult, 'note'> & { note: EncodedNote };

function encodeMarkdown(markdown: string): string {
  if (typeof markdown !== 'string' || markdown.includes('\0')) {
    throw new Error('Chat notes must be Markdown text smaller than 512 KiB.');
  }
  const bytes = new TextEncoder().encode(markdown);
  if (bytes.length > MAX_CHAT_NOTE_BYTES) {
    throw new Error('Chat notes must be Markdown text smaller than 512 KiB.');
  }
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 4096) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 4096));
  }
  return btoa(binary);
}

function decodeNote({ markdownBase64, ...note }: EncodedNote): ChatNote {
  const bytes = Uint8Array.from(atob(markdownBase64), (octet) => octet.charCodeAt(0));
  const markdown = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
  return { ...note, markdown };
}

export const chatNotesBridge: ChatNotesAPI = {
  get: async (threadId) => decodeNote(await invoke<EncodedNote>(CHAT_NOTES_IPC.get, threadId)),
  save: async ({ threadId, expectedRevision, markdown }) => {
    const result = await invoke<EncodedSave>(CHAT_NOTES_IPC.save, {
      threadId, expectedRevision, markdownBase64: encodeMarkdown(markdown),
    });
    const note = decodeNote(result.note);
    if (result.saved) emitChatNoteChange({ kind: 'saved', threadId: note.threadId, revision: note.revision });
    return result.saved ? { saved: true, note } : { saved: false, reason: 'conflict', note };
  },
  onChanged: (callback) => subscribe(CHAT_NOTES_IPC.changed, callback),
};
