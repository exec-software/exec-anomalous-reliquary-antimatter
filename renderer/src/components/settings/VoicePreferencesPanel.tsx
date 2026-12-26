import { useEffect, useRef, useState } from 'react';
import { RefreshCw, ShieldAlert } from 'lucide-react';
import { dictationClient, type DictationSettings, type VoiceInputMode, type VoiceInputProbe } from '../../../../src/ui-bridge/dictation';
import { speechOutputClient, type SpeechSettings } from '../../../../src/ui-bridge/speechOutput';

const field = 'mt-1 w-full rounded-md border border-line bg-surface-0 px-2.5 py-2 text-xs text-ink';

export function VoicePreferencesPanel({ active }: { active: boolean }) {
  const [config, setConfig] = useState<DictationSettings | null>(null);
  const [saved, setSaved] = useState<DictationSettings | null>(null);
  const [probe, setProbe] = useState<VoiceInputProbe | null>(null);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [saving, setSaving] = useState(false);
  const [checking, setChecking] = useState(false);
  const generation = useRef(0);
  useEffect(() => {
    if (!active) return;
    const current = ++generation.current;
    setConfig(null);
    setSaved(null);
    setProbe(null);
    setSaving(false);
    setChecking(false);
    setError('');
    setStatus('');
    void dictationClient.settings().then(next => {
      if (current !== generation.current) return;
      setConfig(next);
      setSaved(next);
    }, cause => {
      if (current === generation.current) setError(cause instanceof Error ? cause.message : 'Could not load Voice settings.');
    });
    return () => { generation.current += 1; };
  }, [active]);

  const change = (patch: Partial<DictationSettings>) => {
    if (!config) return;
    setConfig({ ...config, ...patch });
    setProbe(null);
    setError('');
    setStatus('');
  };
  const save = async () => {
    if (!config) return;
    const current = generation.current;
    setSaving(true);
    setError('');
    setStatus('');
    setProbe(null);
    try {
      const next = await dictationClient.configure({
        sourceId: config.sourceId, model: config.model, inputMode: config.inputMode ?? 'transcriptions',
        allowRemote: config.allowRemote === true,
      });
      if (current !== generation.current) return;
      setConfig(next);
      setSaved(next);
      setStatus('Saved');
    } catch (cause) {
      if (current === generation.current) setError(cause instanceof Error ? cause.message : 'Could not save Voice settings.');
    } finally {
      if (current === generation.current) setSaving(false);
    }
  };
  const checkInput = async () => {
    const current = generation.current;
    setChecking(true);
    setError('');
    setProbe(null);
    try {
      const report = await dictationClient.checkInput();
      if (current === generation.current) setProbe(report);
    } catch (cause) {
      if (current === generation.current) setError(cause instanceof Error ? cause.message : 'Could not check the saved Voice input.');
    } finally {
      if (current === generation.current) setChecking(false);
    }
  };
  const remote = config?.sources.find(source => source.id === config.sourceId)?.remote === true;
  const valid = !!config?.model.trim() && config.sources.some(source => source.id === config.sourceId)
    && (!remote || config.allowRemote);
  const dirty = config?.sourceId !== saved?.sourceId || config?.model !== saved?.model
    || (config?.inputMode ?? 'transcriptions') !== (saved?.inputMode ?? 'transcriptions')
    || !!config?.allowRemote !== !!saved?.allowRemote;

  return <section aria-label="Voice settings">
    <p className="mb-4 text-xs leading-5 text-ink-2">Choose the source and model Voice uses to transcribe your microphone input.</p>
    {config && <>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-xs text-ink-3">Audio input source
          <select className={field} value={config.sourceId} disabled={saving || checking}
            onChange={event => change({ sourceId: event.target.value, allowRemote: false })}>
            <option value="">Choose an input source</option>
            {config.sources.map(source => <option key={source.id} value={source.id}>{source.name}{source.remote ? ' · remote HTTPS' : ''}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3">Input endpoint
          <select aria-label="Voice input endpoint" className={field} value={config.inputMode ?? 'transcriptions'} disabled={saving || checking}
            onChange={event => change({ inputMode: event.target.value as VoiceInputMode })}>
            <option value="realtime">Live streaming · speech-to-text model</option>
            <option value="chat-audio">Audio chat · multimodal model</option>
            <option value="transcriptions">Transcriptions · speech-to-text model</option>
          </select>
        </label>
        <label className="flex items-start gap-2 rounded-md border border-line p-2 text-xs text-ink-3 sm:col-span-2">
          <input type="checkbox" checked={!!config.allowRemote} disabled={!remote || saving || checking}
            onChange={event => change({ allowRemote: event.target.checked })} />
          <span><ShieldAlert size={12} className="mr-1 inline" />Allow sending microphone audio to the selected remote HTTPS source. Its privacy policies and usage charges apply.</span>
        </label>
        <label className="text-xs text-ink-3">Transcription model
          <input className={field} value={config.model} maxLength={300} disabled={saving || checking}
            onChange={event => change({ model: event.target.value })} />
        </label>
      </div>
      {config.sources.length === 0 && <p className="mt-3 text-xs text-ink-3">Add a local source with an audio transcription endpoint in Models &amp; providers.</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" className="rounded-md border border-line px-3 py-2 text-xs text-ink-2 disabled:opacity-50"
          disabled={saving || checking || !valid} onClick={() => void save()}>Save settings</button>
        <button type="button" className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-2 text-xs text-ink-2 disabled:opacity-50"
          disabled={saving || checking || !valid || dirty}
          title={dirty ? 'Save settings before checking the input source.' : 'Read source capabilities without recording audio.'}
          onClick={() => void checkInput()}>
          <RefreshCw size={12} className={checking ? 'animate-spin' : ''} />Check saved input
        </button>
      </div>
    </>}
    {error && <p role="alert" className="mt-3 text-xs text-danger">{error}</p>}
    {status && <p role="status" className="mt-3 text-xs text-ink-3">{status}</p>}
    {probe && <div role="status" className="mt-3 rounded-md border border-line bg-surface-0 p-2 text-[11px] leading-5 text-ink-3">
      <p className="text-ink-2">Input model: {probe.modelAvailable ? 'listed by source' : 'not found in source list'} · Audio input: {probe.input}</p>
      {probe.notes.map(note => <p key={note}>{note}</p>)}
      <p>This checks the saved input source without recording audio or generating speech.</p>
    </div>}
    <SpeechOutputPreferences active={active} />
  </section>;
}

function SpeechOutputPreferences({ active }: { active: boolean }) {
  const [settings, setSettings] = useState<SpeechSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState('');
  const [failure, setFailure] = useState('');
  useEffect(() => {
    if (!active) return;
    let present = true;
    setStatus('');
    setFailure('');
    void speechOutputClient.settings().then((saved) => {
      if (present) setSettings(saved);
    }, (cause) => {
      if (present) setFailure(cause instanceof Error ? cause.message : 'Could not read speech output settings.');
    });
    return () => { present = false; };
  }, [active]);

  if (!settings) return failure ? <p role="alert" className="mt-4 text-xs text-danger">{failure}</p> : null;
  const change = (patch: Partial<SpeechSettings>) => {
    setSettings({ ...settings, ...patch });
    setFailure('');
    setStatus('');
  };
  const save = async () => {
    setSaving(true);
    setFailure('');
    setStatus('');
    try {
      const { sourceId, model, voice, allowRemote } = settings;
      setSettings(await speechOutputClient.configure({ sourceId, model, voice, allowRemote: allowRemote === true }));
      setStatus('Speech output saved.');
    } catch (cause) {
      setFailure(cause instanceof Error ? cause.message : 'Could not save speech output settings.');
    } finally {
      setSaving(false);
    }
  };
  const remote = settings.sources.find(source => source.id === settings.sourceId)?.remote === true;
  return <fieldset className="mt-5 border-t border-line pt-3">
    <legend className="pr-2 text-xs font-medium text-ink">Speech output</legend>
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="text-xs text-ink-3">Speech output source
        <select className={field} value={settings.sourceId} disabled={saving}
          onChange={(event) => change({ sourceId: event.target.value, model: '', voice: '', allowRemote: false })}>
          <option value="">No speech output</option>
          {settings.sources.map(source => <option key={source.id} value={source.id}>{source.name}{source.remote ? ' · remote HTTPS' : ''}</option>)}
        </select>
      </label>
      <label className="text-xs text-ink-3">Speech model
        <input className={field} disabled={saving || !settings.sourceId} maxLength={300} value={settings.model}
          onChange={(event) => change({ model: event.target.value })} />
      </label>
      <label className="text-xs text-ink-3">Voice
        <input className={field} disabled={saving || !settings.sourceId} maxLength={100} value={settings.voice}
          onChange={(event) => change({ voice: event.target.value })} />
      </label>
      <label className="flex items-start gap-2 rounded-md border border-line p-2 text-xs text-ink-3 sm:col-span-2">
        <input type="checkbox" checked={!!settings.allowRemote} disabled={!remote || saving}
          onChange={(event) => change({ allowRemote: event.target.checked })} />
        <span><ShieldAlert size={12} className="mr-1 inline" />Allow sending spoken-response text to the selected remote HTTPS source. Its privacy policies and usage charges apply.</span>
      </label>
    </div>
    <button type="button" className="mt-3 rounded-md border border-line px-3 py-2 text-xs text-ink-2 disabled:opacity-50"
      disabled={saving || (!!settings.sourceId && (!settings.model.trim() || !settings.voice.trim() || (remote && !settings.allowRemote)))}
      onClick={() => void save()}>Save speech output</button>
    {failure && <p role="alert" className="mt-3 text-xs text-danger">{failure}</p>}
    {status && <p role="status" className="mt-3 text-xs text-ink-3">{status}</p>}
  </fieldset>;
}
