import { useEffect, useRef, useState } from 'react';
import { Copy, Mic, Play, Settings, Square, Volume2, VolumeX, X } from 'lucide-react';
import { onAvatarVoiceCommand, publishAvatarVoice } from '../../../../src/ui-bridge/avatar';
import { dictationClient, type VoiceInputMode } from '../../../../src/ui-bridge/dictation';
import type { Message } from '../../types';
import { useSpokenReplies } from '../../voice/useSpokenReplies';
import { coordinateRecordingPlayback, openRecordingChannel } from '../../voice/recordingPlayback';

const button = 'inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-xs text-ink-2 hover:bg-surface-3 disabled:opacity-50';

interface Props {
  threadId: string;
  messages: readonly Message[];
  streamingId: string | null;
  onTranscript(text: string): void;
  onConversationTranscript(text: string, sessionId: string, current: () => boolean): Promise<string | null>;
  onActive(active: boolean): void;
  onSettings(): void;
  onClose(): void;
}

interface VoiceSession {
  id?: string;
  recording?: string;
  realtime: boolean;
  automatic: boolean;
  conversation: boolean;
  cursor: number;
  resumeReplies: boolean;
  batchBusy?: boolean;
  playback?: ReturnType<typeof coordinateRecordingPlayback>;
}

export function LocalDictationPanel({ threadId, messages, streamingId, onTranscript, onConversationTranscript, onActive, onSettings, onClose }: Props) {
  const current = useRef<VoiceSession | null>(null);
  const conversationTranscript = useRef(onConversationTranscript);
  conversationTranscript.current = onConversationTranscript;
  const transcriptDraft = useRef(onTranscript);
  transcriptDraft.current = onTranscript;
  const unsentRef = useRef<string[]>([]);
  const retryingRef = useRef(false);
  const mounted = useRef(true);
  const speech = useSpokenReplies(threadId, messages, streamingId, (abort, interrupt) => {
    const session = current.current;
    if (!session?.realtime) return Promise.resolve(null);
    return session.playback?.prepare(abort, interrupt) ?? Promise.resolve(false);
  });
  const [active, setActive] = useState(false);
  const [phase, setPhase] = useState('');
  const [message, setMessage] = useState('');
  const [realtime, setRealtime] = useState(false);
  const [batchAutomatic, setBatchAutomatic] = useState(true);
  const [savedInputMode, setSavedInputMode] = useState<VoiceInputMode | undefined>();
  const [partial, setPartial] = useState('');
  const [livePhase, setLivePhase] = useState('');
  const [captureMode, setCaptureMode] = useState<'auto' | 'push-to-talk'>('auto');
  const [unsent, setUnsent] = useState<string[]>([]);
  const [retrying, setRetrying] = useState(false);
  const [copyStatus, setCopyStatus] = useState('');
  const [failedReceipt, setFailedReceipt] = useState('');

  const sendTranscript = (session: VoiceSession, text: string) =>
    session.id ? conversationTranscript.current(text, session.id, () => current.current === session && !document.hidden)
      .catch(() => null) : Promise.resolve(null);

  const updateUnsent = (next: string[]) => {
    unsentRef.current = next;
    setUnsent(next);
    setCopyStatus('');
  };

  const deliver = async (session: VoiceSession, text: string) => {
    if (current.current !== session || !session.id) return;
    if (!session.conversation) {
      onTranscript(text);
      setMessage('Transcription added to the draft.');
      return;
    }
    const outcome = unsentRef.current.length ? null : await sendTranscript(session, text);
    if (current.current !== session) {
      if (outcome === null) transcriptDraft.current(text);
      return;
    }
    if (outcome === null) {
      updateUnsent([...unsentRef.current, text]);
      setMessage('Your words were transcribed but could not be sent.');
    } else setMessage(outcome);
  };

  const retryTranscript = async () => {
    const session = current.current;
    const sending = unsentRef.current;
    if (!session?.conversation || !session.id || !sending.length || retryingRef.current) return;
    retryingRef.current = true;
    setRetrying(true);
    try {
      const outcome = await sendTranscript(session, sending[0]);
      if (!mounted.current) {
        if (outcome === null) transcriptDraft.current(sending[0]);
      } else if (outcome !== null) {
        updateUnsent(unsentRef.current.slice(1));
        setMessage(outcome);
      }
    } finally {
      retryingRef.current = false;
      if (mounted.current) setRetrying(false);
    }
  };

  const retire = () => {
    const session = current.current;
    if (!session) return Promise.resolve(true);
    current.current = null;
    session.playback?.close();
    onActive(false);
    return session.id
      ? dictationClient.stopVoice(session.id).then(() => true, () => false)
      : Promise.resolve(true);
  };
  const stop = (resumeReplies = false) => {
    const suspended = current.current?.resumeReplies && !current.current.conversation && resumeReplies;
    const retired = retire();
    setActive(false);
    setFailedReceipt('');
    setPhase('');
    setPartial('');
    setLivePhase('');
    setCaptureMode('auto');
    if (suspended) {
      void retired.then((ended) => {
        if (current.current || document.hidden) return;
        if (ended) speech.resume(); else speech.stop();
      });
    } else speech.stop();
  };
  useEffect(() => {
    mounted.current = true;
    let present = true;
    void dictationClient.settings().then((settings) => {
      if (present) setSavedInputMode(settings.inputMode);
    }, () => undefined);
    const hidden = () => {
      if (document.hidden && current.current) stop();
    };
    document.addEventListener('visibilitychange', hidden);
    return () => {
      present = false;
      mounted.current = false;
      document.removeEventListener('visibilitychange', hidden);
      void retire();
      // Navigation keeps unsubmitted words in their original conversation.
      const remaining = unsentRef.current.slice(retryingRef.current ? 1 : 0);
      if (remaining.length) transcriptDraft.current(remaining.join('\n\n'));
      publishAvatarVoice('', '', { active: false, speaking: false, canMute: false, muted: false });
    };
  }, [threadId]);

  useEffect(() => {
    if (!active) return;
    const session = current.current;
    if (!session?.id) return;
    const id = session.id;
    let timer: number;
    const check = async () => {
      if (session.realtime) {
        const live = await dictationClient.liveProgress(id, session.cursor).catch(() => null);
        if (current.current !== session) return;
        if (live && live.cursor > session.cursor) {
          session.cursor = live.cursor;
          if (live.finals.length) await deliver(session, live.finals.join('\n\n'));
        }
        if (current.current !== session) return;
        if (!live || (!live.more && (live.phase === 'finished' || live.phase === 'failed'))) {
          stop(true);
          setMessage(live?.error || live?.notice || (session.cursor && !session.conversation ? 'Transcription added to the draft.' : 'Voice stopped.'));
          return;
        }
        setPartial(live.partial);
        setLivePhase(live.phase);
        setCaptureMode(live.captureMode);
        switch (live.phase) {
          case 'ready': setPhase('Start listening in the recording window.'); break;
          case 'streaming': setPhase('Listening for speech…'); break;
          case 'manual-idle': setPhase('Hold to talk in the recording window.'); break;
          case 'manual-holding': setPhase('Listening. Release to transcribe.'); break;
          case 'manual-commit-pending':
          case 'manual-finishing': setPhase('Transcribing…'); break;
          case 'clear-pending':
          case 'clearing': setPhase('Updating microphone input…'); break;
          case 'muted': setPhase('Microphone muted.'); break;
          case 'commit-pending':
          case 'finishing':
          case 'finished':
          case 'failed': setPhase('Finishing live transcription…'); break;
          default: setPhase('Connecting to the saved speech source…');
        }
        timer = window.setTimeout(check, 200);
        return;
      }
      const present = await dictationClient.voiceActive(id).catch(() => false);
      if (current.current !== session) return;
      if (present) timer = window.setTimeout(check, 500);
      else {
        stop(true);
        setMessage('Voice stopped.');
      }
    };
    timer = window.setTimeout(check, session.realtime ? 100 : 500);
    return () => window.clearTimeout(timer);
  }, [active, threadId]);

  const record = async (open: () => Promise<string>, session: VoiceSession, retry = false) => {
    if (session.batchBusy) return;
    session.batchBusy = true;
    setPhase(retry ? 'Transcribing…' : 'Opening recording window…');
    setMessage('');
    try {
      const receipt = await open();
      while (current.current === session) {
        const update = await dictationClient.poll(receipt);
        if (current.current !== session) return;
        if (update.phase === 'done' || update.phase === 'segment-done') {
          setFailedReceipt('');
          if (update.text) await deliver(session, update.text);
          else setMessage('The transcription service returned no speech.');
          if (update.phase === 'done' || current.current !== session) return;
          if (unsentRef.current.length) {
            await dictationClient.cancel(receipt);
            return;
          }
          if (!await dictationClient.continueBatch(receipt)) return;
          continue;
        }
        if (update.phase === 'cancelled') {
          setFailedReceipt('');
          setMessage(session.automatic ? 'Listening ended.' : 'Recording cancelled.');
          return;
        }
        if (update.phase === 'retry-audio') {
          setFailedReceipt(receipt);
          setMessage(update.error || 'Could not transcribe the saved audio.');
          return;
        }
        if (update.phase === 'transcribing') setPhase('Transcribing…');
        else if (session.automatic) setPhase(update.phase === 'recording' ? 'Listening for speech…' : 'Start listening in the recording window.');
        else setPhase('Hold the button in the recording window.');
        await new Promise<void>(resolve => window.setTimeout(resolve, 100));
      }
    } catch (failure) {
      if (current.current !== session) return;
      if (!session.id) stop();
      setMessage(failure instanceof Error ? failure.message : 'Could not complete dictation.');
    } finally {
      session.batchBusy = false;
      if (current.current === session) {
        setPhase('');
        if (session.conversation && !session.realtime && session.resumeReplies && !document.hidden) speech.resume();
      }
    }
  };

  const start = async (interruptReply = false, conversation = false) => {
    if (current.current || unsentRef.current.length) return;
    setFailedReceipt('');
    const session: VoiceSession = { realtime, automatic: false, conversation, cursor: 0, resumeReplies: false };
    current.current = session;
    setPhase('Reading the saved Voice settings…');
    try {
      const settings = await dictationClient.settings();
      if (current.current !== session) return;
      setSavedInputMode(settings.inputMode);
      if (settings.inputMode) session.realtime = settings.inputMode === 'realtime';
      session.automatic = !!settings.inputMode && !session.realtime && batchAutomatic;
    } catch (error) {
      if (current.current !== session) return;
      stop();
      setMessage(error instanceof Error ? error.message : 'Could not read the saved Voice settings.');
      return;
    }
    if (interruptReply) {
      if (!speech.interrupt()) {
        current.current = null;
        setPhase('');
        return;
      }
    } else if (!conversation) {
      if (session.realtime && speech.enabled) speech.pause();
      else speech.stop();
    }
    session.resumeReplies = interruptReply || (session.realtime && speech.enabled);
    onActive(true);
    const open = async () => {
      if (session.conversation && !interruptReply) {
        session.resumeReplies = speech.enabled || await speech.start();
        if (current.current !== session) return '';
        if (session.resumeReplies) speech.pause();
      }
      const opened = await dictationClient.startVoice(threadId, session.realtime, session.resumeReplies, session.conversation, session.automatic);
      if (current.current !== session) {
        await dictationClient.stopVoice(opened.sessionId).catch(() => undefined);
        return opened.recordingId;
      }
      session.id = opened.sessionId;
      session.recording = opened.recordingId;
      if (session.realtime && session.resumeReplies && opened.playbackChannel) {
        const channel = openRecordingChannel(opened.playbackChannel);
        if (channel) session.playback = coordinateRecordingPlayback(channel, () => {
          if (current.current === session && !document.hidden) speech.resume();
        });
      }
      setActive(true);
      return opened.recordingId;
    };
    if (session.realtime) {
      setMessage('');
      setPhase('Connecting to the saved speech source…');
      void open().catch((error: unknown) => {
        if (current.current !== session) return;
        stop(true);
        setMessage(error instanceof Error ? error.message : 'Could not start live transcription.');
      });
    } else void record(open, session);
  };
  const holdAgain = () => {
    const session = current.current;
    if (!session?.id || phase || failedReceipt || unsentRef.current.length) return;
    const id = session.id;
    if (session.conversation && session.resumeReplies) speech.pause();
    else if (!session.resumeReplies || !speech.suspended) speech.stop();
    void record(() => dictationClient.recordVoice(id), session);
  };
  const retryAudio = () => {
    const session = current.current;
    if (!session?.id || session.realtime || !failedReceipt) return;
    const id = session.id;
    if (session.conversation && session.resumeReplies) speech.pause();
    void record(() => dictationClient.retryAudio(id, failedReceipt), session, true);
  };

  useEffect(() => {
    const session = current.current;
    const canMute = !!session?.realtime && ['streaming', 'muted', 'manual-idle', 'manual-holding'].includes(livePhase);
    publishAvatarVoice(session?.id ?? '', session?.recording ?? '', {
      active: active && !!session?.conversation, speaking: speech.speaking, canMute, muted: livePhase === 'muted',
    });
  }, [active, livePhase, speech.speaking]);

  useEffect(() => onAvatarVoiceCommand((command, id) => {
    const session = current.current;
    if (!session?.conversation || !session.id || session.id !== id) return;
    if (command === 'voice-stop') {
      stop();
      setMessage('Voice stopped.');
    } else if (command === 'voice-interrupt' && speech.interrupt()) speech.resume();
  }));

  return <section className="rounded-xl border border-line bg-surface-2 p-3" aria-label="Voice">
    <div className="flex flex-wrap items-center gap-2">
      {active ? <>
        {!current.current?.realtime && <button type="button" className={button} disabled={!!phase || !!unsent.length || !!failedReceipt} onClick={holdAgain}><Mic size={13} />{current.current?.automatic ? 'Open Auto detect' : 'Open Hold to Talk'}</button>}
        <button type="button" className={button} onClick={() => { stop(true); setMessage('Voice stopped.'); }}><Square size={12} />Stop Voice</button>
      </> : <button type="button" className={button} disabled={!!phase || !!unsent.length} onClick={(event) => { if (event.isTrusted) start(false, true); }}><Play size={12} />Start microphone</button>}
      <button type="button" className={button} aria-pressed={speech.enabled} disabled={!!phase}
        onClick={() => { if (speech.enabled) speech.stop(); else void speech.start(); }}>
        {speech.enabled ? <VolumeX size={13} /> : <Volume2 size={13} />}
        {speech.enabled ? 'Stop speaking replies' : 'Speak replies'}
      </button>
      <label className="flex items-center gap-1.5 text-[11px] text-ink-3">Mode
        <select aria-label="Voice input mode" disabled={active || !!phase || savedInputMode === 'realtime'}
          title={active && current.current?.realtime ? 'Change microphone mode in the recording window.'
            : savedInputMode === 'realtime' ? 'Change microphone mode in the recording window.' : undefined}
          value={active && current.current?.realtime ? captureMode
            : (savedInputMode === 'realtime' || (savedInputMode ? batchAutomatic : realtime)) ? 'auto' : 'push-to-talk'}
          className="rounded-md border border-line bg-surface-0 px-2 py-1.5 text-xs text-ink-2"
          onChange={(event) => {
            const automatic = event.target.value === 'auto';
            if (savedInputMode) setBatchAutomatic(automatic);
            else setRealtime(automatic);
            setMessage('');
          }}>
          <option value="auto">Auto detect</option>
          <option value="push-to-talk">Hold to talk</option>
        </select>
      </label>
      {speech.speaking && !active && !phase && <button type="button" className={button}
        onClick={(event) => { if (event.isTrusted) start(true); }}><VolumeX size={13} />Interrupt &amp; listen</button>}
      <button type="button" className={button} onClick={() => { stop(); onSettings(); }}><Settings size={13} />Voice settings</button>
      <button type="button" className={`${button} ml-auto`} onClick={() => { stop(); onClose(); }}><X size={13} />Close</button>
    </div>
    <div className="mt-2 flex items-baseline gap-2 text-[11px]">
      <p role="status" className="min-w-0 flex-1 text-ink-3">
        {phase || (current.current?.conversation ? message || speech.status : speech.status || message)
          || (active && !current.current?.conversation ? 'Dictation adds editable text to this chat draft.' : 'Voice sends your speech to this chat.')}
      </p>
      {!active && <button type="button" disabled={!!phase || !!unsent.length}
        className="shrink-0 text-accent hover:underline disabled:opacity-50"
        onClick={(event) => { if (event.isTrusted) start(); }}>Dictate a draft</button>}
    </div>
    {partial && <p aria-label="Live transcript" className="mt-1 whitespace-pre-wrap text-xs text-ink-2">{partial}</p>}
    {active && failedReceipt && <button type="button" className={`${button} mt-2`} disabled={!!phase}
      onClick={(event) => { if (event.isTrusted) retryAudio(); }}>Retry saved audio</button>}
    {unsent.length > 0 && <div className="mt-2 rounded-md border border-line bg-surface-0 p-2">
      <label className="block text-[11px] text-ink-3">Unsent transcript
        <textarea readOnly aria-label="Unsent voice transcript" value={unsent.join('\n\n')}
          className="mt-1 max-h-36 min-h-16 w-full resize-y bg-transparent text-xs leading-5 text-ink" />
      </label>
      <div className="mt-2 flex flex-wrap gap-2">
        <button type="button" className={button} disabled={!active || retrying || !current.current?.conversation}
          onClick={() => void retryTranscript()}>Retry sending</button>
        <button type="button" className={button}
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(unsent.join('\n\n'));
              setCopyStatus('Copied.');
            } catch {
              setCopyStatus('Select and copy the text above.');
            }
          }}><Copy size={12} />Copy</button>
        <button type="button" className={button} disabled={retrying}
          onClick={() => { onTranscript(unsent.join('\n\n')); updateUnsent([]); setMessage('Voice transcript kept as a draft.'); }}>Keep as draft</button>
        <button type="button" className={button} disabled={retrying}
          onClick={() => { updateUnsent([]); setMessage(''); }}>Dismiss transcript</button>
      </div>
      {copyStatus && <p role="status" className="mt-1 text-[10px] text-ink-3">{copyStatus}</p>}
    </div>}
  </section>;
}
