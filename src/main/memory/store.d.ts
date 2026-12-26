/**
 * Memory: notes that outlast a conversation.
 *
 * Every conversation used to start from nothing. Whatever a person had explained — that they
 * commit straight to master, that the GPU source is the one to use, that a model reads a silent
 * prompt as a hang when it is a load — had to be explained again, and a correction made on
 * Tuesday was a mistake repeated on Wednesday. These are the notes that carry it across.
 *
 * Two scopes, because a fact is either about the person or about the work. Notes about the user
 * live in ~/.antimatter/memory and are read into every conversation; notes about a project live
 * in ~/.antimatter/projects/<project>/memory and are read into conversations working in it. A
 * project normally follows the git checkout. An explicitly declared NIL application inside a
 * repository owns separate notes, so a validation app does not inherit another app's history.
 *
 * Both are private app state rather than files in the project. A model writing notes into the
 * repository it is working on would put them in front of every `git status` and every commit;
 * a project's own checked-in instructions are a separate thing, read by instructions.ts.
 *
 * One Markdown file per note, with its name and a one-line description in frontmatter. That is
 * the layout Claude Code's memory uses, so a note moved between the two reads the same, and it
 * means a person can read, fix or delete a note with nothing but a text editor.
 */
export type MemoryScope = 'user' | 'project';
export interface MemoryNote {
    /** The file's name without `.md`. Stable across edits, including a rename. */
    id: string;
    scope: MemoryScope;
    name: string;
    /** The one line a conversation sees before it asks for the rest. */
    description: string;
    content: string;
    /** When the file last changed, in ms since the epoch. */
    updatedAt: number;
}
export interface NoteInput {
    name: string;
    description?: string;
    content: string;
}
export interface MemorySettings {
    /** Notes are read into conversations, and the conversation's model is given the tools to keep them. */
    enabled: boolean;
    /** A project's own AGENTS.md (or CLAUDE.md) is read into conversations and agent runs in it. */
    instructions: boolean;
}
export declare const DEFAULT_SETTINGS: MemorySettings;
export declare const MAX_NAME = 80;
export declare const MAX_DESCRIPTION = 200;
/** A note, not a document. Anything longer belongs in the project, with a note pointing at it. */
export declare const MAX_CONTENT = 16000;
/** Where the notes live. Main sets it once; tests point it at a scratch directory. */
export declare const useRoot: (path: string) => void;
export declare const location: () => string;
/** Electron owns the real userData path, where settings go; main sets it once at startup. */
export declare const useConfigPath: (path: string) => void;
export declare function settings(): MemorySettings;
export declare function saveSettings(patch: unknown): MemorySettings;
export declare const revision: () => number;
/** Marks the notes as changed by a person, so conversations already open read them again. */
export declare function bumpRevision(): number;
/**
 * The checkout a workspace is in: the nearest directory at or above it holding `.git`, as a
 * directory or as the file a worktree or submodule has instead. Null outside any repository.
 */
export declare function repositoryTop(workspace: string): string | null;
/**
 * The directory a workspace's project notes belong to.
 *
 * Ordinary subdirectories share repository notes. A nearest NIL project manifest declares an
 * application boundary, including when several applications live in one validation repository.
 * Any of the driver's manifest formats counts: a v2 NILData project is as much an application as
 * a legacy JSON one, and recognising only the latter silently merged a current-format project's
 * notes into its parent repository's.
 * Worktrees retain the same relative application identity in their main checkout.
 */
export declare function projectRoot(workspace: string): string;
export declare const userDirectory: () => string;
export declare const projectDirectoryFor: (projectRootPath: string, claim?: boolean) => string;
export declare function directoryFor(scope: MemoryScope, projectRootPath: string | null, claim?: boolean): string;
export interface ProjectSummary {
    root: string;
    directory: string;
    notes: number;
    /** The newest note's time, or null with none. */
    updatedAt: number | null;
}
/** Every project with notes of its own, most recently changed first. */
export declare function knownProjects(): ProjectSummary[];
/**
 * A file name for a note, from its name: `Push straight to master` → `push-straight-to-master`.
 * A name with nothing Latin in it would slug to nothing, so it gets a stable hash instead.
 */
export declare function slugFor(name: string): string;
export declare function parseNote(id: string, scope: MemoryScope, text: string, updatedAt: number): MemoryNote;
export declare function serializeNote(note: Pick<MemoryNote, 'name' | 'description' | 'content'>): string;
export declare function readNotes(directory: string, scope: MemoryScope): MemoryNote[];
/**
 * The note a name refers to: by id, then by name, then by the id that name would have.
 *
 * A model asks for notes by the name it was shown, a person's hand-made file may be named
 * anything, and a note renamed from the page keeps its file. All three have to find it.
 */
export declare function findNote(notes: MemoryNote[], reference: string): MemoryNote | null;
/** Why a note cannot be kept as written, or null when it can. */
export declare function credentialIn(input: NoteInput): string | null;
/** The note as it will be stored, or the reason it cannot be. */
export declare function normalizeInput(input: NoteInput): {
    name: string;
    description: string;
    content: string;
} | string;
export interface SavedNote {
    note: MemoryNote;
    /** False when an existing note was replaced. */
    created: boolean;
}
/**
 * Saves a note under its name: one with that name already is replaced, anything else is new.
 *
 * This is the model's way in. Replacing by name is what lets it correct a note rather than pile a
 * second, contradicting one beside it, and the prompt tells it so.
 */
export declare function rememberNote(scope: MemoryScope, projectRootPath: string | null, input: NoteInput): SavedNote;
/**
 * Saves a note from the Memory page: `id` names the one being edited, and without one the note is
 * new even if another has the same name — a person adding a note has not asked to overwrite one.
 */
export declare function saveNote(scope: MemoryScope, projectRootPath: string | null, input: NoteInput & {
    id?: string;
}): SavedNote;
/** Deletes one note. False when there was nothing by that id to delete. */
export declare function removeNote(scope: MemoryScope, projectRootPath: string | null, id: string): boolean;
export declare function notesFor(scope: MemoryScope, projectRootPath: string | null): MemoryNote[];
