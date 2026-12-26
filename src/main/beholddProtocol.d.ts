import type { NativeBeholddInfo } from '../api/beholdd';
/** A model-list envelope or a familiar port must never be mistaken for native capability evidence. */
export declare function parseNativeBeholddInfo(value: unknown): NativeBeholddInfo | null;
/**
 * Probe without loading a model. Null means an older endpoint. An explicitly unknown runtime,
 * malformed responses, and unavailable services are not permission to use legacy APIs.
 */
export declare function probeNativeBeholdd(baseUrl: string, options?: {
    apiKey?: string;
    timeoutMs?: number;
}): Promise<NativeBeholddInfo | null>;
