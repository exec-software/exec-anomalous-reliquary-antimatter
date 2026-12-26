/**
 * The Vault: credentials the user holds and an agent may *use* without ever being shown.
 *
 * Two rules shape everything here, and they are the whole point of the feature:
 *
 *  1. A secret is sealed by the operating system's keyring and is never written in the clear.
 *     Unlike `sourceStore`, there is **no plaintext fallback**. An API key written in plain text
 *     is a tolerable degradation — the file is 0600 and the key is scoped to one service. A
 *     machine password is not: it is the key to the box, and often reused elsewhere. On a session
 *     with no real keyring the Vault refuses to store anything and says so, which is a worse
 *     product and a correct one.
 *
 *  2. The plaintext never leaves this process. It is not returned by any tool, does not cross IPC
 *     to the renderer, is not written into a transcript, and is not handed to the bundled MCP
 *     child. It reaches a command only as an environment variable on a shell this process spawns
 *     (see ./grants and src/main/terminal.ts).
 *
 * What the model gets instead is the *metadata*: a tag to name the credential by, who it is for,
 * and a note saying what it is. That is enough to pick the right one; the value itself is
 * delivered past the model rather than through it.
 */
export type VaultSecretKind = 'password' | 'token' | 'passphrase' | 'key';
/** Everything about a credential except the credential. Safe to cross IPC and to show a model. */
export interface VaultEntrySummary {
    id: string;
    /** The handle a model names in `vault_use`. Lowercase, stable, unique: `sudo`, `github`. */
    tag: string;
    label: string;
    kind: VaultSecretKind;
    /** Not a secret: an account name is routinely printed by the very commands that need it. */
    username?: string;
    /** Free text shown to the model so it can tell two similar credentials apart. */
    notes?: string;
    /** The environment variable a granted secret arrives under, derived from the tag. */
    envName: string;
    createdAt: number;
    updatedAt: number;
    /** When a grant last handed this secret to a command. */
    usedAt?: number;
    useCount: number;
}
export declare const useStorePath: (path: string) => void;
/**
 * Whether the machine can keep a secret at all.
 *
 * Deliberately the strict check — Electron's Linux `basic_text` backend reports encryption as
 * available while protecting it with a key compiled into the binary, which for a machine password
 * is indistinguishable from plaintext.
 */
export declare const sealingAvailable: () => boolean;
/**
 * A tag is an identifier a model types, so it is narrow on purpose: one token, no spaces, no
 * case to get wrong, and nothing that could be mistaken for shell syntax when it is interpolated
 * into the name of an environment variable.
 */
export declare const normalizeTag: (value: unknown) => string;
/** The variable a granted secret arrives under. Derived, never stored, so a rename cannot desync it. */
export declare const envNameFor: (tag: string) => string;
export interface VaultStatus {
    enabled: boolean;
    /** False when no OS keyring is present; the Vault then cannot be turned on. */
    sealingAvailable: boolean;
    supportsConversationGrants?: boolean;
    entries: VaultEntrySummary[];
    path: string;
}
export declare const status: () => VaultStatus;
/**
 * Read on every tool-list build, so it reads the flag rather than assembling every summary.
 * A keyring that has gone away means off, exactly as `status` reports it.
 */
export declare const enabled: () => boolean;
export declare const setEnabled: (next: boolean) => VaultStatus;
export interface VaultEntryInput {
    tag: string;
    label?: string;
    kind?: VaultSecretKind;
    username?: string;
    notes?: string;
    /** Required when creating; omitted on an edit that keeps the stored secret. */
    secret?: string;
}
/** Adds a credential, or updates the one with the same tag in place. */
export declare function save(input: VaultEntryInput): VaultStatus;
export declare function remove(tag: string): VaultStatus;
export declare const find: (tag: string) => VaultEntrySummary | null;
/**
 * Unseals one secret. **Main process only** — the one function in this module that returns
 * plaintext, called only by ./grants when arming a grant the user has just approved.
 */
export declare function unseal(tag: string): string;
/** Records that a grant handed this secret to a command. The count is shown in Settings. */
export declare function recordUse(tag: string): void;
/** Drops the in-memory copy so the next read comes from disk. */
export declare const forget: () => void;
