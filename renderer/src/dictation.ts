import './dictation.css';
import { browserVoiceAudio } from './voice/browserAudio';
import { bytesToBase64, encodeMonoPcm16, encodeMonoWav, MAX_UTTERANCE_SECONDS, PcmSegmenter, resampleMono, rms, VOICE_SAMPLE_RATE } from './voice/pcm';
import { StreamingPcmResampler } from './voice/streamingPcm';
import type { VoiceMicrophone } from './voice/types';
import { openRecordingChannel, playbackWatchdogMs, readReplySignal } from './voice/recordingPlayback';
import { SpeechOnset } from './voice/speechOnset';

const hold = document.querySelector<HTMLButtonElement>('#hold')!;
const mute = document.querySelector<HTMLButtonElement>('#mute')!;
const cancel = document.querySelector<HTMLButtonElement>('#cancel')!;
const interrupt = document.querySelector<HTMLButtonElement>('#interrupt')!;
const status = document.querySelector<HTMLElement>('#status')!;
const modeControl = document.querySelector<HTMLLabelElement>('#mode-control')!;
const inputMode = document.querySelector<HTMLSelectElement>('#mode')!;
const audio = browserVoiceAudio();
const resample = new StreamingPcmResampler();
const samples = new Float32Array(VOICE_SAMPLE_RATE * MAX_UTTERANCE_SECONDS);
let size = 0;
let authority = '';
let voiceSession = false;
let liveMode = false;
let automaticBatch = false;
let renewableSession = false;
let batchSending = false;
let microphone: VoiceMicrophone | undefined;
let phase: 'ready' | 'holding' | 'sending' | 'closed' = 'ready';
let timer: number | undefined;
// Batch a quarter-second of PCM per request to keep up with native capture.
const liveFrame = new Float32Array(VOICE_SAMPLE_RATE / 4);
const liveQueue: { generation: number; pcm: Uint8Array; audible: boolean }[] = [];
const liveAppendByteLimit = 32_000; // Match the native PCM append limit.
const liveAppendBatchLimit = 4;
const liveQueueFrameLimit = 24; // At most six seconds while the local bridge catches up.
let liveWidth = 0;
let liveGeneration = 0;
let liveMuted = false;
let liveSending: Promise<void> | null = null;
let liveControl: Promise<void> | null = null;
let liveInputMode: 'auto' | 'push-to-talk' = 'auto';
let manualHold: { started: Promise<void>; forwarding: boolean } | null = null;
let replyChannel: BroadcastChannel | null = null;
let playbackTimer: number | undefined;
let quietAfterInterrupt = 0;
let waitingForQuiet = false;
const onset = new SpeechOnset();
const batchSegmenter = new PcmSegmenter({
  onSpeechStart: () => { status.textContent = 'Speech detected…'; },
  onSpeechEnd: () => { status.textContent = 'Listening for speech…'; },
  onUtterance: (frames, rate) => { void submitBatchSegment(frames, rate); },
});

interface RecordingPlayback {
  id: string;
  prepared: boolean;
  playing: boolean;
  requested: boolean;
  trailing: Float32Array[];
  trailingWidth: number;
  rate: number;
}
let replyPlayback: RecordingPlayback | null = null;
const wait = (delay: number) => new Promise<void>(resolve => window.setTimeout(resolve, delay));

interface LiveControls {
  phase: string;
  generation: number;
}

async function request<T = { phase: string }>(action: string, ...args: unknown[]): Promise<T> {
  const response = await fetch('/api/bridge', {
    method: 'POST', mode: 'same-origin', keepalive: action === 'dismiss' || action === 'fail' || action === 'stop-voice',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ channel: 'dictation:' + action, args: [authority, ...args] }),
  });
  const body = await response.json();
  if (!response.ok || !body.ok) throw new Error(body.error || 'The recording window did not respond.');
  return body.result;
}

function stopAudio() {
  window.clearTimeout(timer);
  mute.disabled = true;
  inputMode.disabled = true;
  manualHold = null;
  batchSegmenter.reset();
  microphone?.stop();
  microphone = undefined;
  closeReplyChannel();
  void Promise.resolve(audio.close()).catch(() => undefined);
}

function clearReplySamples() {
  onset.reset();
  if (!replyPlayback) return;
  for (const frame of replyPlayback.trailing) frame.fill(0);
  replyPlayback.trailing = [];
  replyPlayback.trailingWidth = 0;
  replyPlayback.rate = 0;
}

function closeReplyChannel() {
  window.clearTimeout(playbackTimer);
  clearReplySamples();
  replyPlayback = null;
  replyChannel?.postMessage({ kind: 'closed' });
  replyChannel?.close();
  replyChannel = null;
  interrupt.hidden = true;
}

function announceListening() {
  waitingForQuiet = false;
  quietAfterInterrupt = 0;
  replyChannel?.postMessage({ kind: 'ready' });
}

function liveStatus(interrupted = false) {
  interrupt.hidden = !replyPlayback?.playing || replyPlayback.requested;
  if (liveMuted) status.textContent = 'Microphone muted.';
  else if (liveInputMode === 'push-to-talk') {
    status.textContent = manualHold?.forwarding ? 'Listening. Release to transcribe.' : 'Hold to talk.';
  }
  else if (replyPlayback?.playing) status.textContent = 'Voice response · speak to interrupt';
  else status.textContent = interrupted ? 'Reply interrupted. Listening for speech…' : 'Listening for speech…';
}

function watchPlayback() {
  window.clearTimeout(playbackTimer);
  playbackTimer = window.setTimeout(() => fail(new Error('The reply playback stopped responding. Start Voice again.')), playbackWatchdogMs);
}

function askToInterrupt() {
  if (!replyPlayback?.playing || replyPlayback.requested) return;
  replyPlayback.requested = true;
  interrupt.hidden = true;
  replyChannel?.postMessage({ kind: 'interrupt', id: replyPlayback.id });
}

function readPlaybackAudio(input: Float32Array, rate: number) {
  if (!canForwardLive()) return;
  const play = replyPlayback;
  if (play) {
    if (!play.playing || liveMuted) return;
    if (!play.requested) {
      if (onset.push(input, rate)) {
        play.rate = rate;
        askToInterrupt();
      }
      return;
    }
    if (play.rate === rate && play.trailingWidth + input.length <= rate / 2 && play.trailing.length < 256) {
      play.trailing.push(input.slice());
      play.trailingWidth += input.length;
    }
    return;
  }
  onLiveSamples(resample.push(input, rate));
  if (waitingForQuiet) {
    quietAfterInterrupt = rms(input) < .035 ? quietAfterInterrupt + input.length * 1000 / rate : 0;
    if (quietAfterInterrupt >= 650) announceListening();
  }
}

function attachReplyChannel(key: string) {
  const channel = openRecordingChannel(key);
  if (!channel) return;
  replyChannel = channel;
  channel.onmessage = async ({ data }: MessageEvent<unknown>) => {
    const message = readReplySignal(data);
    if (!message || phase !== 'holding' || !microphone || channel !== replyChannel) return;
    if (message.kind === 'listen' && !replyPlayback && !waitingForQuiet) { announceListening(); return; }
    if (!('id' in message)) return;
    if (message.kind === 'prepare' && !replyPlayback && !waitingForQuiet) {
      const play: RecordingPlayback = {
        id: message.id, prepared: false, playing: false, requested: false, trailing: [], trailingWidth: 0, rate: 0,
      };
      replyPlayback = play;
      // Anything already sent was captured before playback. Pause fresh PCM before acknowledging.
      clearLiveQueue();
      liveFrame.fill(0);
      liveWidth = 0;
      resample.reset();
      watchPlayback();
      await liveSending?.catch(() => undefined);
      if (phase === 'holding' && replyPlayback === play) {
        play.prepared = true;
        channel.postMessage({ kind: 'prepared', id: play.id });
      }
      return;
    }
    const play = replyPlayback;
    if (!play || message.id !== play.id) return;
    if (message.kind === 'prepare' && play.prepared) {
      channel.postMessage({ kind: 'prepared', id: play.id });
    } else if (message.kind === 'pulse' && play.prepared) {
      watchPlayback();
      channel.postMessage({ kind: 'alive', id: play.id });
    } else if (message.kind === 'playing' && play.prepared) {
      play.playing = true;
      watchPlayback();
      liveStatus();
    } else if (message.kind === 'stopped' || message.kind === 'finished') {
      window.clearTimeout(playbackTimer);
      if (message.kind === 'stopped' && play.requested && canForwardLive()) {
        waitingForQuiet = true;
        quietAfterInterrupt = 0;
        if (play.rate) {
          onset.drain((input, rate) => onLiveSamples(resample.push(input, rate)));
          for (const input of play.trailing) onLiveSamples(resample.push(input, play.rate));
        }
      }
      clearReplySamples();
      replyPlayback = null;
      liveStatus(message.kind === 'stopped');
      if (message.kind === 'stopped' && !waitingForQuiet) announceListening();
    }
  };
  announceListening();
}

async function attachActiveReplyChannel() {
  const deadline = performance.now() + 4000;
  try {
    // getUserMedia can resolve before the native host has observed its active capture state.
    while (phase === 'holding' && performance.now() < deadline) {
      if ((await request('status')).phase === 'recording') {
        const key = await request<string>('live-playback-channel');
        if (phase === 'holding' && key) attachReplyChannel(key);
        return;
      }
      await wait(75);
    }
  } catch {
    // The verified child lease may disappear while opening playback coordination.
  }
}

function dismiss() {
  if (phase === 'closed' || phase === 'sending') return;
  phase = 'closed';
  stopAudio();
  samples.fill(0);
  liveFrame.fill(0);
  clearLiveQueue();
  if (authority) void request('dismiss').catch(() => undefined);
}

function stopVoice() {
  if ((!liveMode && phase === 'sending') || phase === 'closed') return;
  phase = 'closed';
  hold.disabled = true;
  cancel.disabled = true;
  stopAudio();
  samples.fill(0);
  liveFrame.fill(0);
  clearLiveQueue();
  if (authority) void request('stop-voice').catch(() => undefined);
}

function fail(reason: unknown) {
  phase = 'closed';
  hold.disabled = true;
  stopAudio();
  samples.fill(0);
  liveFrame.fill(0);
  clearLiveQueue();
  status.textContent = reason instanceof Error ? reason.message : 'The microphone could not be started.';
  if (authority) void request('fail').catch(() => undefined);
}

async function submitBatchSegment(input: Float32Array, rate: number) {
  const mic = microphone;
  if (batchSending || phase !== 'holding' || !mic) { input.fill(0); return; }
  batchSending = true;
  mic.setMuted(true);
  status.textContent = 'Transcribing…';
  let wav: Uint8Array | undefined;
  try {
    const pcm = resampleMono(input, rate);
    try { wav = encodeMonoWav(pcm); }
    finally { pcm.fill(0); }
    await request('submit', bytesToBase64(wav));
  } catch (reason) {
    if (phase === 'holding') fail(reason);
    return;
  } finally {
    input.fill(0);
    wav?.fill(0);
  }
  try {
    while (phase === 'holding') {
      if ((await request('status')).phase === 'recording') {
        if (phase !== 'holding') return;
        batchSegmenter.reset();
        mic.setMuted(false);
        batchSending = false;
        status.textContent = 'Listening for speech…';
        return;
      }
      await wait(180);
    }
  } catch {
    if (phase === 'holding') {
      phase = 'closed';
      stopAudio();
    }
  }
}

async function finish() {
  if (phase !== 'holding') return;
  if (size < VOICE_SAMPLE_RATE / 10) {
    status.textContent = 'Hold the button while speaking.';
    dismiss();
    return;
  }
  phase = 'sending';
  hold.disabled = true;
  cancel.disabled = true;
  stopAudio();
  status.textContent = 'Transcribing…';
  const wav = encodeMonoWav(samples.subarray(0, size));
  samples.fill(0);
  try { await request('submit', bytesToBase64(wav)); }
  catch (reason) { fail(reason); }
  finally { wav.fill(0); }
}

function prepareLiveAppends(generation: number) {
  const packets: { audio: string; audible: boolean }[] = [];
  let count = 0;
  while (count < liveQueue.length && packets.length < liveAppendBatchLimit) {
    const start = count;
    let byteCount = 0;
    let audible = false;
    for (const frame of liveQueue.slice(start)) {
      if (frame.generation !== generation || byteCount + frame.pcm.length > liveAppendByteLimit) break;
      count++;
      byteCount += frame.pcm.length;
      audible ||= frame.audible;
    }
    if (count === start) break;
    const frames = liveQueue.slice(start, count);
    let pcm = frames[0].pcm;
    if (frames.length > 1) {
      pcm = new Uint8Array(byteCount);
      let offset = 0;
      for (const frame of frames) {
        pcm.set(frame.pcm, offset);
        offset += frame.pcm.length;
      }
    }
    packets.push({ audio: bytesToBase64(pcm), audible });
    if (frames.length > 1) pcm.fill(0);
  }
  return { count, packets };
}

function flushLiveAudio(): Promise<void> {
  if (!liveSending) {
    liveSending = (async () => {
      while (liveQueue.length && phase === 'holding') {
        const frame = liveQueue[0];
        // Send the first frame promptly and group backlog without growing provider messages.
        const { count, packets } = prepareLiveAppends(frame.generation);
        let accepted: boolean;
        try {
          if (packets.length > 1) {
            accepted = await request<boolean>('live-audio-batch', frame.generation, packets);
          } else {
            const [{ audio, audible }] = packets;
            accepted = await request<boolean>('live-audio', frame.generation, audio, audible);
          }
        }
        catch (failure) {
          // Mute may discard the queued frame while its bridge request is still in flight.
          if (liveQueue[0] !== frame) continue;
          throw failure;
        }
        if (liveQueue[0] !== frame) continue;
        if (accepted) {
          for (const sent of liveQueue.splice(0, count)) sent.pcm.fill(0);
        }
        else await wait(20);
      }
    })().finally(() => { liveSending = null; });
  }
  return liveSending;
}

function queueLiveFrame() {
  if (!liveWidth) return;
  if (liveQueue.length >= liveQueueFrameLimit) throw new Error('The live transcription source could not keep up with the recording.');
  const pcm = liveFrame.subarray(0, liveWidth);
  liveQueue.push({
    generation: liveGeneration,
    pcm: encodeMonoPcm16(pcm),
    audible: renewableSession && pcm.length >= VOICE_SAMPLE_RATE / 10 && rms(pcm) >= 0.009,
  });
  liveFrame.fill(0);
  liveWidth = 0;
}

function canForwardLive() {
  return !liveMuted && !liveControl && (liveInputMode === 'auto' || !!manualHold?.forwarding);
}

function clearLiveQueue() {
  for (const frame of liveQueue) frame.pcm.fill(0);
  liveQueue.length = 0;
}

function discardLiveAudio() {
  clearLiveQueue();
  liveFrame.fill(0);
  liveWidth = 0;
  resample.reset();
  clearReplySamples();
  if (waitingForQuiet) announceListening();
}

function updateLiveControls() {
  const enabled = phase === 'holding' && !!microphone && !liveControl;
  inputMode.disabled = !enabled;
  mute.disabled = !enabled;
  if (liveInputMode === 'push-to-talk') {
    hold.textContent = 'Hold to talk';
    hold.disabled = !enabled || liveMuted;
  } else {
    hold.textContent = 'Start listening';
    hold.disabled = true;
  }
}

function runLiveControl(work: () => Promise<void>) {
  if (liveControl || phase !== 'holding' || !microphone) return;
  liveControl = work().catch((reason: unknown) => {
    if (phase === 'holding') fail(reason);
  }).finally(() => {
    liveControl = null;
    if (phase === 'holding') {
      updateLiveControls();
      liveStatus();
    }
  });
  updateLiveControls();
}

async function waitForLivePhase(wanted: string, pending: readonly string[]) {
  while (phase === 'holding') {
    const current = await request<LiveControls>('live-ready');
    if (current.phase === wanted && current.generation === liveGeneration) return;
    if (!pending.includes(current.phase)) throw new Error('The live recording ended while changing microphone input.');
    await wait(100);
  }
}

async function toggleLiveMute() {
  if (!liveMuted) {
    const held = manualHold;
    manualHold = null;
    liveMuted = true;
    microphone?.setMuted(true);
    discardLiveAudio();
    status.textContent = 'Muting microphone…';
    await held?.started;
    if (phase !== 'holding') return;
    const updated = await request<LiveControls>('live-mute', liveGeneration);
    liveGeneration = updated.generation;
    await waitForLivePhase('muted', ['clear-pending', 'clearing']);
    mute.textContent = 'Unmute';
  } else {
    const resumed = await request<LiveControls>('live-resume', liveGeneration);
    if (phase !== 'holding') return;
    liveGeneration = resumed.generation;
    resample.reset();
    liveMuted = false;
    microphone?.setMuted(liveInputMode === 'push-to-talk');
    mute.textContent = 'Mute mic';
  }
}

function switchLiveInput(next: 'auto' | 'push-to-talk') {
  if (next === liveInputMode) return;
  runLiveControl(async () => {
    const held = manualHold;
    manualHold = null;
    microphone?.setMuted(true);
    discardLiveAudio();
    status.textContent = 'Changing microphone mode…';
    await held?.started;
    if (phase !== 'holding') return;
    const updated = await request<LiveControls>('live-input-mode', liveGeneration, next);
    liveGeneration = updated.generation;
    const resumedPhase = liveMuted ? 'muted' : next === 'auto' ? 'streaming' : 'manual-idle';
    await waitForLivePhase(resumedPhase, ['clear-pending', 'clearing']);
    if (phase !== 'holding') return;
    liveInputMode = next;
    microphone?.setMuted(liveMuted || next === 'push-to-talk');
  });
}

function beginLiveHold() {
  if (phase !== 'holding' || liveMuted || liveControl || manualHold || !microphone) return;
  const held = { started: Promise.resolve(), forwarding: false };
  manualHold = held;
  held.started = request<LiveControls>('live-hold-start', liveGeneration).then((opened) => {
    if (phase !== 'holding') return;
    liveGeneration = opened.generation;
    if (manualHold !== held) return;
    resample.reset();
    held.forwarding = true;
    microphone?.setMuted(false);
    askToInterrupt();
    liveStatus();
  });
  void held.started.catch((reason: unknown) => { if (phase === 'holding') fail(reason); });
}

function endLiveHold(cancelled = false) {
  if (!manualHold) return;
  runLiveControl(async () => {
    const held = manualHold;
    manualHold = null;
    microphone?.setMuted(true);
    if (cancelled) discardLiveAudio();
    status.textContent = cancelled ? 'Clearing microphone input…' : 'Transcribing…';
    await held?.started;
    if (phase !== 'holding') return;
    if (!cancelled) {
      queueLiveFrame();
      await flushLiveAudio();
    }
    if (phase !== 'holding') return;
    const ended = await request<LiveControls>(cancelled ? 'live-hold-cancel' : 'live-hold-end', liveGeneration);
    liveGeneration = ended.generation;
    await waitForLivePhase('manual-idle', ['clear-pending', 'clearing', 'manual-commit-pending', 'manual-finishing']);
  });
}

function onLiveSamples(frames: Float32Array) {
  if (!canForwardLive()) return;
  try {
    for (const sample of frames) {
      liveFrame[liveWidth++] = sample;
      if (liveWidth === liveFrame.length) queueLiveFrame();
    }
    if (liveQueue.length && !liveSending) {
      void flushLiveAudio().catch((error: unknown) => { if (phase === 'holding') fail(error); });
    }
  } catch (reason) { fail(reason); }
}

async function start() {
  if (phase !== 'ready' || !authority) return;
  phase = 'holding';
  if (liveMode || automaticBatch) hold.disabled = true;
  status.textContent = 'Starting microphone…';
  const unlocked = audio.unlock?.();
  try {
    await unlocked;
    if (phase !== 'holding') return;
    const armed = await request<{ phase: string; playbackRequested?: boolean }>('arm');
    const deadline = performance.now() + 4500;
    while (phase === 'holding') {
      if ((await request('status')).phase === 'armed') break;
      if (performance.now() >= deadline) throw new Error('The microphone could not be armed.');
      await wait(45);
    }
    if (phase !== 'holding') return;
    const started = await audio.capture((input, rate) => {
      if (phase !== 'holding' || liveMuted) return;
      if (liveMode) { readPlaybackAudio(input, rate); return; }
      if (automaticBatch) {
        if (!batchSending && microphone) batchSegmenter.feed(input, rate);
        return;
      }
      const resampled = resample.push(input, rate);
      const frames = resampled.subarray(0, samples.length - size);
      samples.set(frames, size);
      size += frames.length;
      if (size >= samples.length) void finish();
    }, fail);
    if (phase !== 'holding') { started.stop(); return; }
    microphone = started;
    if (liveMode) {
      mute.hidden = false;
      modeControl.hidden = false;
      updateLiveControls();
    }
    status.textContent = liveMode || automaticBatch ? 'Listening for speech…' : 'Listening. Release to transcribe.';
    if (liveMode && armed.playbackRequested && started.echoCancellation) void attachActiveReplyChannel();
    if (!liveMode && !automaticBatch) timer = window.setTimeout(() => void finish(), MAX_UTTERANCE_SECONDS * 1000);
  } catch (reason) {
    if (phase === 'holding') fail(reason);
  }
}

hold.addEventListener('pointerdown', (event) => {
  if (!event.isTrusted || event.button !== 0 || !event.isPrimary || automaticBatch || (liveMode && liveInputMode === 'auto')) return;
  hold.setPointerCapture(event.pointerId);
  if (liveMode) beginLiveHold(); else void start();
});
hold.addEventListener('pointerup', () => { if (liveMode) endLiveHold(); else if (!automaticBatch) void finish(); });
hold.addEventListener('pointercancel', () => { if (liveMode) endLiveHold(true); else if (!automaticBatch) dismiss(); });
hold.addEventListener('lostpointercapture', () => { if (liveMode) endLiveHold(true); });
hold.addEventListener('click', (event) => { if ((automaticBatch || (liveMode && liveInputMode === 'auto')) && event.isTrusted) void start(); });
inputMode.addEventListener('change', (event) => {
  if (event.isTrusted) switchLiveInput(inputMode.value === 'push-to-talk' ? 'push-to-talk' : 'auto');
});
function setLiveMuted(desired: boolean) {
  if (liveMode && desired !== liveMuted) runLiveControl(toggleLiveMute);
}
mute.addEventListener('click', (event) => {
  if (event.isTrusted) setLiveMuted(!liveMuted);
});
Object.defineProperty(window, 'setDictationMuted', {
  value: (token: string, desired: boolean) => {
    if (authority && token === authority) setLiveMuted(desired);
  },
});
interrupt.addEventListener('click', (event) => { if (event.isTrusted) askToInterrupt(); });
hold.addEventListener('keydown', (event) => {
  if (!event.isTrusted || !['Enter', ' '].includes(event.key) || automaticBatch || (liveMode && liveInputMode === 'auto')) return;
  event.preventDefault();
  if (event.repeat) return;
  if (liveMode) beginLiveHold(); else void start();
});
hold.addEventListener('keyup', (event) => {
  if (!event.isTrusted || !['Enter', ' '].includes(event.key) || automaticBatch || (liveMode && liveInputMode === 'auto')) return;
  event.preventDefault();
  if (liveMode) endLiveHold(); else if (!automaticBatch) void finish();
});
cancel.addEventListener('click', () => {
  if (voiceSession && !automaticBatch) stopVoice();
  else if (phase === 'closed' && authority) void request('dismiss').catch(() => undefined);
  else dismiss();
});
window.addEventListener('pagehide', () => { if (liveMode) stopVoice(); else dismiss(); });
hold.addEventListener('blur', () => { if (liveMode) endLiveHold(true); });
window.addEventListener('blur', () => {
  if (liveMode) endLiveHold(true);
  else if (!automaticBatch && phase === 'holding') dismiss();
});
window.addEventListener('keydown', (event) => { if (event.key === 'Escape') cancel.click(); });

Object.defineProperty(window, 'nilwebviewMicrophoneTrackLive', {
  value: () => renewableSession && phase === 'holding' && microphone?.originalTrackLive?.() === true,
});

Object.defineProperty(window, 'attachDictation', {
  value: (token: string, manual = false, realtime = false, conversation = false, automatic = false, renewable = false) => {
    if (authority || window.top !== window || !/^[a-f0-9]{48}$/.test(token)) return;
    authority = token;
    voiceSession = manual;
    liveMode = realtime;
    automaticBatch = automatic;
    renewableSession = renewable;
    if (voiceSession) cancel.textContent = 'Stop Voice';
    cancel.disabled = false;
    if (liveMode) {
      document.querySelector('h1')!.textContent = 'Live transcription';
      document.querySelector('main > p')!.textContent = conversation
        ? 'Voice sends your speech to this chat as you pause.'
        : 'Speech goes to your chat draft as you pause.';
      document.querySelector('main > p')!.append(renewable ? ' Long pauses may end the recording.' : ' Voice stops after five minutes.');
      hold.textContent = 'Start listening';
      status.textContent = 'Connecting to the saved speech source…';
      void waitForLiveSource();
      return;
    }
    if (automaticBatch) {
      cancel.textContent = 'Stop listening';
      document.querySelector('h1')!.textContent = 'Auto detect Voice';
      document.querySelector('main > p')!.textContent = conversation
        ? 'Voice sends your speech to this chat as you pause.'
        : 'Speech goes to your chat draft as you pause.';
      if (!renewable) document.querySelector('main > p')!.append(' Listening stops after five minutes.');
      hold.textContent = 'Start listening';
    } else if (conversation) {
      document.querySelector('main > p')!.textContent =
        'Hold the button to record up to 20 seconds. Release to send your speech to this chat.';
    }
    hold.disabled = false;
    status.textContent = 'Ready to record.';
  },
});

async function waitForLiveSource() {
  while (phase === 'ready') {
    try {
      const live = await request<LiveControls>('live-ready');
      if (phase !== 'ready') return;
      if (live.phase === 'ready') {
        liveGeneration = live.generation;
        hold.disabled = false;
        status.textContent = 'Ready to listen.';
        return;
      }
      await wait(110);
    } catch (reason) {
      if (phase === 'ready') fail(reason);
      return;
    }
  }
}
