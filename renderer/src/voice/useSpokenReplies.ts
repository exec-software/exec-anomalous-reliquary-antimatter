import { useEffect, useRef, useState } from 'react';
import { speechOutputClient } from '../../../src/ui-bridge/speechOutput';
import type { Message } from '../types';
import { nextVoiceNarration, type VoiceNarrationState, type VoiceNarrationUtterance } from '../voiceNarration';
import { browserVoiceAudio } from './browserAudio';
import type { PlaybackPermit } from './recordingPlayback';

interface Playback {
  controller: AbortController;
  binding: string;
  replies: Map<string, VoiceNarrationState>;
  pending: VoiceNarrationUtterance[];
  active: { utterance: VoiceNarrationUtterance; controller: AbortController; started: boolean } | null;
  suspended: boolean;
}

export function useSpokenReplies(
  threadId: string, messages: readonly Message[], streamingId: string | null,
  preparePlayback: (abort: AbortController, interrupt: () => boolean) => Promise<PlaybackPermit | false | null>,
) {
  const audio = useRef<ReturnType<typeof browserVoiceAudio> | null>(null);
  const playback = useRef<Playback | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [suspended, setSuspended] = useState(false);
  const [status, setStatus] = useState('');

  const close = () => {
    playback.current?.controller.abort();
    playback.current?.active?.controller.abort();
    playback.current = null;
    if (audio.current) void audio.current.close();
    audio.current = null;
  };
  const stop = () => {
    close();
    setEnabled(false);
    setSpeaking(false);
    setSuspended(false);
    setStatus('');
  };
  const interrupt = (expected?: NonNullable<Playback['active']>): boolean => {
    const session = playback.current;
    const active = session?.active;
    if (!session || !active?.started || (expected && expected !== active) || session.suspended || active.controller.signal.aborted) return false;
    const { messageId } = active.utterance;
    const reply = session.replies.get(messageId);
    if (reply) reply.suppressed = true;
    session.pending = session.pending.filter((utterance) => utterance.messageId !== messageId);
    session.suspended = true;
    active.controller.abort();
    audio.current?.stopPlayback();
    setSuspended(true);
    setSpeaking(false);
    setStatus('');
    return true;
  };
  const pause = () => {
    const session = playback.current;
    if (!session || session.suspended || interrupt()) return;
    session.suspended = true;
    session.active?.controller.abort();
    setSuspended(true);
    setSpeaking(false);
  };
  const resume = () => {
    const session = playback.current;
    if (!session?.suspended) return;
    session.suspended = false;
    setSuspended(false);
    setStatus('Speaking new replies is on.');
  };
  useEffect(() => {
    const hidden = () => { if (document.hidden) stop(); };
    document.addEventListener('visibilitychange', hidden);
    return () => { document.removeEventListener('visibilitychange', hidden); close(); };
  }, [threadId]);

  const start = async () => {
    if (playback.current) return enabled;
    const controller = new AbortController();
    const session: Playback = { controller, binding: '', replies: new Map(), pending: [], active: null, suspended: false };
    playback.current = session;
    audio.current ??= browserVoiceAudio();
    try {
      await audio.current.unlock?.();
      session.binding = await speechOutputClient.prepare(threadId);
      if (controller.signal.aborted) return false;
      for (const message of messages) {
        if (message.role !== 'assistant') continue;
        session.replies.set(message.id, {
          messageId: message.id, source: message.content, consumedOffset: message.content.length,
          commentaryCount: 0, spoken: [], flushCount: 0, finalEmitted: message.id !== streamingId, suppressed: false,
        });
      }
      setStatus('Speaking new replies is on.');
      setEnabled(true);
      return true;
    } catch (failure) {
      if (controller.signal.aborted) return false;
      stop();
      setStatus(failure instanceof Error ? failure.message : 'Could not start speech output.');
      return false;
    }
  };

  useEffect(() => {
    const session = playback.current;
    const player = audio.current;
    if (!enabled || !session || !player) return;
    for (const message of messages) {
      if (message.role !== 'assistant' || !message.content.trim()) continue;
      const update = nextVoiceNarration(session.replies.get(message.id), {
        messageId: message.id, role: message.role, content: message.content, streaming: message.id === streamingId,
        failed: message.meta?.failed, tools: message.meta?.tools,
      });
      session.replies.set(message.id, update.state);
      for (const utterance of update.utterances) {
        if (session.pending.length < 8) session.pending.push(utterance);
      }
    }
    const play = async () => {
      if (session.active || session.suspended || !session.pending.length) return;
      while (session.pending.length && !session.suspended && !session.controller.signal.aborted) {
        const active = { utterance: session.pending.shift()!, controller: new AbortController(), started: false };
        session.active = active;
        const { signal } = active.controller;
        let permit: PlaybackPermit | null = null;
        try {
          setStatus('Preparing speech…');
          const startPlayback = () => {
            active.started = true;
            permit?.start();
            setSpeaking(true);
            setStatus('Speaking…');
          };
          if (player.playStream) {
            const stream = speechOutputClient.stream(threadId, active.utterance.text, session.binding, signal);
            const ready = async function* () {
              let prepared = false;
              for await (const frame of stream) {
                if (!prepared) {
                  const permission = await preparePlayback(active.controller, () => interrupt(active));
                  if (permission === false || signal.aborted) return;
                  permit = permission;
                  prepared = true;
                }
                yield frame;
              }
            };
            await player.playStream(ready(), signal, () => {}, startPlayback);
          } else {
            const bytes = await speechOutputClient.synthesize(threadId, active.utterance.text, session.binding, signal);
            if (signal.aborted) continue;
            const permission = await preparePlayback(active.controller, () => interrupt(active));
            if (permission === false || signal.aborted) continue;
            permit = permission;
            await player.play({ mimeType: 'audio/wav', bytes }, signal, () => {}, startPlayback);
          }
        } catch (failure) {
          if (signal.aborted) continue;
          stop();
          setStatus(failure instanceof Error ? failure.message : 'Could not play this reply.');
          return;
        } finally {
          permit?.finish();
          session.active = null;
          if (playback.current === session) setSpeaking(false);
        }
      }
      if (!session.suspended && !session.controller.signal.aborted) setStatus('Speaking new replies is on.');
    };
    void play();
  }, [enabled, suspended, messages, streamingId, threadId]);

  return { enabled, suspended, speaking, status, start, stop, interrupt, pause, resume };
}
