import { createAppearanceBridge } from './appearance';
import { desktopWindowAuthority } from './desktopWindow';

export type AvatarFace = 'atom' | 'robot' | 'cat';
export type AvatarVoiceCommand = 'voice-open' | 'voice-stop' | 'voice-mute' | 'voice-interrupt';
type AvatarCommand = 'open' | 'hide' | AvatarFace | AvatarVoiceCommand;
export interface AvatarVoiceState { active: boolean; speaking: boolean; canMute: boolean; muted: boolean }
export type AvatarState = { kind: AvatarFace; running: number; approvals: number; voice?: AvatarVoiceState };
type NativeWindow = Window & {
  readonly __antimatterAvatarCommand?: (kind: AvatarCommand) => void;
  readonly __antimatterAvatarVoiceState?: (session: string, recording: string, state: AvatarVoiceState) => void;
};

export function publishAvatarVoice(session: string, recording: string, state: AvatarVoiceState): void {
  (window as NativeWindow).__antimatterAvatarVoiceState?.(session, recording, state);
}

export function onAvatarVoiceCommand(listener: (command: AvatarVoiceCommand, session: string) => void): () => void {
  const receive = (event: Event) => {
    const detail = (event as CustomEvent<{ command: AvatarVoiceCommand; session: string }>).detail;
    if (!desktopWindowAuthority() || document.hidden || !detail) return;
    if (!['voice-open', 'voice-stop', 'voice-mute', 'voice-interrupt'].includes(detail.command)) return;
    listener(detail.command, detail.session);
  };
  window.addEventListener('antimatter:avatar-voice-command', receive);
  return () => window.removeEventListener('antimatter:avatar-voice-command', receive);
}

const { initial, get, onChanged } = createAppearanceBridge();

function command(kind: AvatarCommand): void {
  (window as NativeWindow).__antimatterAvatarCommand?.(kind);
}

export const desktopAvatar = Object.freeze({
  appearance: { initial, get, onChanged },
  openApp: () => command('open'),
  voiceControl: (action: AvatarVoiceCommand) => command(action),
  choose: (kind: AvatarFace) => command(kind),
  hide: () => command('hide'),
  onState(callback: (state: AvatarState) => void) {
    const listener = (event: Event) => {
      const detail = (event as CustomEvent<AvatarState>).detail;
      if (!detail || !['atom', 'robot', 'cat'].includes(detail.kind)) return;
      callback({ kind: detail.kind, running: detail.running, approvals: detail.approvals, voice: detail.voice });
    };
    window.addEventListener('antimatter:avatar-state', listener);
    return () => window.removeEventListener('antimatter:avatar-state', listener);
  },
});
