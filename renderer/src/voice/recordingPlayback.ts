const replies = new Set(['prepare', 'prepared', 'playing', 'interrupt', 'stopped', 'finished', 'pulse', 'alive']);
type ReplyKind = 'prepare' | 'prepared' | 'playing' | 'interrupt' | 'stopped' | 'finished' | 'pulse' | 'alive';
type ReplySignal = { kind: 'ready' | 'listen' | 'closed' } | { kind: ReplyKind; id: string };

export const playbackWatchdogMs = 4000;

export function openRecordingChannel(key: string) {
  if (!/^[a-f0-9]{48}$/.test(key) || typeof BroadcastChannel === 'undefined') return null;
  return new BroadcastChannel('antimatter-recording-playback-' + key);
}

export function readReplySignal(value: unknown): ReplySignal | null {
  if (!value || typeof value !== 'object') return null;
  const { kind, id } = value as { kind?: unknown; id?: unknown };
  if (kind === 'ready' || kind === 'listen' || kind === 'closed') return { kind };
  if (typeof kind === 'string' && replies.has(kind) && typeof id === 'string' && /^[a-f0-9]{32}$/.test(id)) {
    return { kind: kind as ReplyKind, id };
  }
  return null;
}

export interface PlaybackPermit {
  start(): void;
  finish(): void;
}

interface PendingPlayback {
  id: string;
  accept(permit: PlaybackPermit | false): void;
  interrupt(): boolean;
  cancel(): void;
  detach(): void;
  heard: number;
  ready: boolean;
  playing: boolean;
}

/** Coordinates actual reply playback with the one native Auto detect recording that owns this channel. */
export function coordinateRecordingPlayback(channel: BroadcastChannel, available: () => void) {
  let pending: PendingPlayback | null = null;
  let closed = false;
  let waitingForRecorder = true;
  const send = (message: ReplySignal) => { if (!closed) channel.postMessage(message); };

  const finish = (play: PendingPlayback, interrupted = false) => {
    if (pending !== play) return;
    pending = null;
    if (interrupted) waitingForRecorder = true;
    play.detach();
    send({ kind: interrupted ? 'stopped' : 'finished', id: play.id });
    play.accept(false);
  };
  const close = () => {
    if (closed) return;
    if (pending) {
      const play = pending;
      if (!play.playing || !play.interrupt()) play.cancel();
      finish(play);
    }
    closed = true;
    window.clearInterval(timer);
    channel.close();
  };
  const timer = window.setInterval(() => {
    const play = pending;
    if (!play) {
      if (waitingForRecorder) send({ kind: 'listen' });
      return;
    }
    if (performance.now() - play.heard > (play.ready ? playbackWatchdogMs : 1800)) { close(); return; }
    send({ kind: play.ready ? 'pulse' : 'prepare', id: play.id });
  }, 750);

  channel.onmessage = ({ data }: MessageEvent<unknown>) => {
    const message = readReplySignal(data);
    if (!message || closed) return;
    if (message.kind === 'ready') {
      waitingForRecorder = false;
      available();
      return;
    }
    if (message.kind === 'closed') { close(); return; }
    const play = pending;
    if (!play || !('id' in message) || message.id !== play.id) return;
    if (message.kind === 'prepared' && !play.ready) {
      play.heard = performance.now();
      play.ready = true;
      play.accept({
        start: () => {
          if (pending !== play) return;
          play.playing = true;
          send({ kind: 'playing', id: play.id });
        },
        finish: () => finish(play),
      });
    } else if (message.kind === 'alive' && play.ready) play.heard = performance.now();
    else if (message.kind === 'interrupt' && play.playing) {
      // Stop the exact source synchronously before allowing any retained PCM to leave the recording.
      finish(play, play.interrupt());
    }
  };
  send({ kind: 'listen' });

  return {
    close,
    prepare(abort: AbortController, interrupt: () => boolean): Promise<PlaybackPermit | false> {
      const { signal } = abort;
      if (closed || pending || signal.aborted) return Promise.resolve(false);
      return new Promise(resolve => {
        const play: PendingPlayback = {
          id: crypto.randomUUID().replaceAll('-', ''), ready: false, playing: false, heard: performance.now(),
          interrupt, cancel: () => abort.abort(), accept: resolve, detach: () => signal.removeEventListener('abort', cancel),
        };
        const cancel = () => {
          // A playing source receives this abort too. Its play() finally calls finish after stopping it.
          if (!play.playing) finish(play);
        };
        pending = play;
        signal.addEventListener('abort', cancel, { once: true });
        send({ kind: 'prepare', id: play.id });
      });
    },
  };
}
