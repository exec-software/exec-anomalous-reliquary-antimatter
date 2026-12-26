import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

export type VoiceInputMode = 'transcriptions' | 'chat-audio' | 'realtime';

export interface DictationSettings {
  sourceId: string;
  model: string;
  inputMode?: VoiceInputMode;
  allowRemote?: boolean;
  sources: { id: string; name: string; remote?: boolean }[];
}

export type VoiceInputProbe = import('../main/voice/backend').VoiceBackendCapabilities;

export interface LiveVoiceProgress {
  phase: string;
  captureMode: 'auto' | 'push-to-talk';
  partial: string;
  error: string;
  notice: string;
  cursor: number;
  more: boolean;
  finals: string[];
}

function authority() {
  const token = desktopWindowAuthority();
  if (!token) throw new Error('Open the Antimatter desktop window to dictate.');
  return token;
}

export const dictationClient = {
  settings: async () => invoke<DictationSettings>('dictation:settings', authority()),
  configure: async (settings: Pick<DictationSettings, 'sourceId' | 'model' | 'inputMode' | 'allowRemote'>) =>
    invoke<DictationSettings>('dictation:configure', authority(), settings),
  checkInput: async () => invoke<VoiceInputProbe>('dictation:probe', authority()),
  begin: async (threadId: string) => invoke<string>('dictation:begin', authority(), threadId),
  startVoice: async (threadId: string, realtime: boolean, speakReplies: boolean, conversation = false, automatic = false) =>
    invoke<{ sessionId: string; recordingId: string; playbackChannel?: string }>(
      conversation ? 'dictation:conversation-begin' : realtime ? 'dictation:live-begin' : 'dictation:voice-begin',
      authority(), threadId, ...(conversation ? [realtime, speakReplies, automatic] : [realtime ? speakReplies : automatic])),
  liveProgress: async (sessionId: string, cursor: number) =>
    invoke<LiveVoiceProgress | null>('dictation:live-progress', authority(), sessionId, cursor),
  recordVoice: async (sessionId: string) => invoke<string>('dictation:voice-record', authority(), sessionId),
  retryAudio: async (sessionId: string, receipt: string) => invoke<string>('dictation:voice-retry', authority(), sessionId, receipt),
  voiceActive: async (sessionId: string) => invoke<boolean>('dictation:voice-active', authority(), sessionId),
  stopVoice: async (sessionId: string) => invoke<boolean>('dictation:voice-end', authority(), sessionId),
  poll: async (receipt: string) => invoke<{ phase: string; text?: string; error?: string }>('dictation:poll', authority(), receipt),
  continueBatch: async (receipt: string) => invoke<boolean>('dictation:batch-continue', authority(), receipt),
  cancel: async (receipt: string) => invoke<boolean>('dictation:cancel', authority(), receipt),
};
