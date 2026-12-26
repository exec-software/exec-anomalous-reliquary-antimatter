import type { ProviderConfig, ProviderKind } from '../api/types';
/**
 * Product/connector identity. The actual request schema is `protocol`, not this label.
 *
 * A stored source always has one; `ProviderConfig` leaves it optional because a config can also
 * be assembled in-process, and the request path must not assume a kind it was never given.
 */
export type SourceKind = ProviderKind;
export interface InferenceSource extends ProviderConfig {
    kind: SourceKind;
    createdAt: number;
}
/** Safe to cross IPC. The stored/decrypted credential itself never leaves the main process. */
export interface PublicInferenceSource extends Omit<InferenceSource, 'apiKey'> {
    credentialConfigured: boolean;
}
export declare const publicSource: (source: InferenceSource) => PublicInferenceSource;
export declare const list: () => InferenceSource[];
/** Lists sources without decrypting or serializing their credentials. */
export declare const listPublic: () => PublicInferenceSource[];
/** Main-process-only lookup for operations that need the stored credential. */
export declare const find: (id: string) => InferenceSource | null;
/**
 * Adds a source, or replaces the one with the same id in place.
 *
 * Replacing in place matters beyond cosmetics: filtering and appending moved a source to the
 * end of the list every time its models were refreshed, and anything treating the first source
 * as the default — the orchestrator's provider fallback — silently changed which one that was.
 */
export declare const save: (source: InferenceSource) => InferenceSource;
/** Replaces only a source's credential, preserving its identity, catalog, and profile bindings. */
export declare const replaceCredential: (id: string, apiKey: string) => InferenceSource | null;
export declare const remove: (id: string) => void;
export declare const storeLocation: () => string;
/** Drops the in-memory copy so the next read comes from disk. */
export declare const forget: () => void;
/**
 * Notices a store written by something other than this process, and returns a stop function.
 *
 * Until this existed, the store was read exactly once per launch and cached forever, so a source
 * added by anything but the Settings page — a provisioning script, a stack installed from the hub,
 * an edit by hand — stayed invisible until the app was restarted, with no indication that the file
 * and the picker disagreed.
 *
 * Only additions and edits propagate. The provider manager is told about the sources now on disk;
 * it is not told to forget one that vanished, because a half-written or briefly-truncated file
 * would then silently disconnect a working source. Removal stays a deliberate act in Settings.
 */
export declare function watchStore(onChanged: () => void, intervalMs?: number): () => void;
/**
 * Whether every configured key is currently stored with keyring-grade encryption.
 * Linux basic_text deliberately reports false, and a plaintext fallback remains visible as such
 * even if a secure keyring becomes available later.
 */
export declare const keysAreEncrypted: () => boolean;
