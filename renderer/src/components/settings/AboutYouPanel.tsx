import { useEffect, useRef, useState } from 'react';
import { Brain } from 'lucide-react';
import type { Person } from '../../types';

interface Props {
  /** Opens the Memory page, where what Antimatter has worked out about you is kept. */
  onOpenMemory: () => void;
}

const BLANK: Person = { name: '', pronouns: '', about: '', updatedAt: 0 };
const legacyFields = { name: 60, pronouns: 40, about: 2000 } as const;
type ProfilePatch = Partial<Pick<Person, keyof typeof legacyFields>>;

export async function readV55Profile(file: File): Promise<ProfilePatch> {
  if (file.size > 32_768) throw new Error('The v55 profile file exceeds 32 KiB.');
  let snapshot: unknown;
  try {
    snapshot = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()));
  } catch {
    throw new Error('The v55 profile file is unreadable.');
  }
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot) || !('version' in snapshot) || snapshot.version !== 1) {
    throw new Error('Choose a version 1 user.json file from Antimatter v55.');
  }

  const source = snapshot as Record<string, unknown>;
  const patch: ProfilePatch = {};
  for (const field of ['name', 'pronouns', 'about'] as const) {
    if (!Object.prototype.hasOwnProperty.call(source, field)) continue;
    const value = source[field];
    if (typeof value !== 'string' || /\p{Surrogate}/u.test(value)) {
      throw new Error('The v55 name, pronouns, and About you fields must be valid text.');
    }
    if (value.length > legacyFields[field]) throw new Error('A v55 profile field exceeds its size limit.');
    patch[field] = value;
  }
  if (!Object.keys(patch).length) throw new Error('The v55 profile has no profile fields to import.');
  return patch;
}

const reason = (error: unknown): string =>
  (error instanceof Error ? error.message : String(error)).replace(/^Error invoking remote method '[^']+':\s*(Error:\s*)?/, '');

/**
 * Who Antimatter is talking to.
 *
 * A name is the smallest thing that makes a local assistant somebody's rather than anybody's, and
 * the one it cannot work out for itself. The pronouns field is here for the same reason the prompt
 * mentions it: without one, a model writing about you in the third person guesses from your name.
 *
 * What you write here is yours — the model is told it and never edits it. What it works out about
 * you as you work lands in Memory instead, where it can be read and thrown out.
 */
export function AboutYouPanel({ onOpenMemory }: Props) {
  const [saved, setSaved] = useState<Person | null>(null);
  const [draft, setDraft] = useState<Person>(BLANK);
  const [pending, setPending] = useState<'save' | 'import' | null>(null);
  const importInput = useRef<HTMLInputElement>(null);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');

  useEffect(() => {
    let cancelled = false;
    window.electronAPI.user
      .get()
      .then((person) => {
        if (cancelled) return;
        setSaved(person);
        setDraft(person);
      })
      .catch((cause) => {
        if (cancelled) return;
        console.error('Could not read who you are:', cause);
        setError(`Could not read this: ${reason(cause)}`);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // The model can fill in a name it was told, so take the change rather than showing a stale
  // field — unless something is half-typed here, which is the one thing not to overwrite.
  const editing = useRef({ draft, saved });
  editing.current = { draft, saved };
  useEffect(
    () =>
      window.electronAPI.onMemoryChanged(() => {
        window.electronAPI.user
          .get()
          .then((person) => {
            setSaved(person);
            if (!dirty(editing.current.draft, editing.current.saved)) setDraft(person);
          })
          .catch((cause) => console.error('Could not read who you are:', cause));
      }),
    []
  );

  const changed = dirty(draft, saved);

  const persist = async (operation: 'save' | 'import', getPatch: () => ProfilePatch | Promise<ProfilePatch>) => {
    if (pending) return;
    setPending(operation);
    setError('');
    setNote('');
    try {
      const person = await window.electronAPI.user.set(await getPatch());
      setSaved(person);
      setDraft(person);
      setNote(operation === 'import' ? 'v55 profile imported.' : person.name ? `Antimatter will call you ${person.name}.` : 'Saved.');
    } catch (cause) {
      setError(`Could not ${operation} the profile. ${reason(cause)}`);
    } finally {
      setPending(null);
    }
  };

  const field =
    'w-full rounded-md border border-line bg-surface-3 px-2 py-1.5 text-xs text-ink placeholder:text-ink-3 focus:border-primary/60 focus:outline-none';

  return (
    <div>
      {error && (
        <p role="alert" className="mb-2 rounded-md border border-danger/50 bg-danger/5 px-2 py-1.5 text-[11px] text-danger">
          {error}
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        <label className="min-w-48 flex-1">
          <span className="mb-1 block text-[11px] font-medium text-ink">Name</span>
          <input
            value={draft.name}
            disabled={!!pending}
            onChange={(event) => setDraft({ ...draft, name: event.target.value })}
            placeholder="What to call you"
            maxLength={60}
            className={field}
          />
        </label>
        <label className="w-40">
          <span className="mb-1 block text-[11px] font-medium text-ink">Pronouns</span>
          <input
            value={draft.pronouns}
            disabled={!!pending}
            onChange={(event) => setDraft({ ...draft, pronouns: event.target.value })}
            placeholder="they/them"
            maxLength={40}
            className={field}
          />
        </label>
      </div>

      <label className="mt-2 block">
        <span className="mb-1 block text-[11px] font-medium text-ink">About you</span>
        <textarea
          value={draft.about}
          disabled={!!pending}
          onChange={(event) => setDraft({ ...draft, about: event.target.value })}
          placeholder="Anything every conversation should know: what you work on, how you like to be worked with, what you would rather it did not do."
          rows={4}
          maxLength={2000}
          className={`${field} resize-y leading-relaxed`}
        />
      </label>

      <div className="mt-2 flex flex-wrap items-center gap-2">
        <p className="min-w-0 flex-1 text-[11px] leading-relaxed text-ink-3">
          Saved locally and included in prompts sent to your selected inference provider.
          Antimatter can also learn your name and pronouns from chat; the rest is yours to write.
        </p>
        {changed && (
          <button
            type="button"
            onClick={() => setDraft(saved ?? BLANK)}
            disabled={!!pending}
            className="rounded-md border border-line px-2.5 py-1 text-[11px] text-ink-2 transition hover:text-ink"
          >
            Undo
          </button>
        )}
        <button
          type="button"
          onClick={() => void persist('save', () => ({ name: draft.name, pronouns: draft.pronouns, about: draft.about }))}
          disabled={!changed || !!pending}
          className="rounded-md bg-primary px-2.5 py-1 text-[11px] font-medium text-on-primary transition hover:bg-primary-strong disabled:opacity-50"
        >
          {pending === 'save' ? 'Saving…' : 'Save'}
        </button>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button type="button" disabled={!saved || changed || !!pending} aria-describedby="v55-profile-hint"
          onClick={() => importInput.current?.click()}
          className="rounded border border-line px-2 py-1 text-xs text-ink-2 hover:bg-surface-2 disabled:opacity-50">
          {pending === 'import' ? 'Importing…' : 'Import v55 profile'}
        </button>
        <p id="v55-profile-hint" className="text-xs text-ink-2">
          {changed ? 'Save or undo your changes before importing.' : 'Choose your v55 user.json file.'}
        </p>
        <input ref={importInput} aria-label="Antimatter v55 profile" type="file" accept=".json,application/json" hidden onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = '';
          if (file && saved && !changed) void persist('import', () => readV55Profile(file));
        }} />
      </div>

      {note && !changed && (
        <p role="status" className="mt-1 text-[11px] text-accent">
          {note}
        </p>
      )}

      <button
        type="button"
        onClick={onOpenMemory}
        className="mt-3 flex w-full items-start gap-2 rounded-md border-t border-line-soft pt-3 text-left transition hover:text-ink"
      >
        <Brain size={14} className="mt-0.5 shrink-0 text-ink-3" aria-hidden="true" />
        <span className="text-[11px] leading-relaxed text-ink-2">
          <span className="font-medium text-ink">Manage memory</span> · Review, edit, or delete preferences learned from your conversations.
        </span>
      </button>
    </div>
  );
}

const dirty = (draft: Person, saved: Person | null): boolean =>
  !!saved && (draft.name !== saved.name || draft.pronouns !== saved.pronouns || draft.about !== saved.about);
