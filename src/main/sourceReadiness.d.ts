import type { ProviderConfig } from '../api/types';
/**
 * Whether a source can be sent a turn yet.
 *
 * A striped llama.cpp host answers `/health` with `503 {"message":"Loading model"}` for as long
 * as it is pulling weights across the network — a quarter of an hour for a 237 GiB checkpoint
 * over two RPC peers — and only then with `{"status":"ok"}`. Sending during that window is not
 * merely futile: the request selects a slot, reaches for a peer that has not finished, and the
 * host aborts. The conversation goes with it, and the load starts again from nothing.
 *
 * So this exists to hold the composer shut, not to decorate it. Which means the states it does
 * *not* claim matter as much as the one it does.
 */
export type ReadinessState = 'ready' | 'startable' | 'loading' | 'unreachable' | 'unknown';
export interface SourceReadiness {
    state: ReadinessState;
    /** A server status or an actionable explanation from the app-owned startup lifecycle. */
    detail?: string;
}
/** The message a server put in an OpenAI-shaped error envelope, or the raw body if it used none. */
export declare function healthDetail(body: string): string | undefined;
/**
 * Classifies one `/health` answer.
 *
 * Exported for its own sake: the mapping from a status code to "may the person type" is the whole
 * of this feature's risk, and it is worth asserting on without a server.
 */
export declare function classifyHealth(status: number, body: string): SourceReadiness;
/**
 * Asks one source whether it is ready.
 *
 * Every failure mode resolves to a state rather than throwing: this is polled from the renderer on
 * a timer, and a rejected promise there would either spam the console or, worse, be caught into a
 * default that blocks the composer.
 */
export declare function readSourceReadiness(source: Pick<ProviderConfig, 'baseUrl' | 'apiKey'>, timeoutMs?: number): Promise<SourceReadiness>;
/** A failed health probe is eligible for first-request startup only through its actual owner. */
export declare function readSourceWithStartup(source: Pick<ProviderConfig, 'baseUrl' | 'apiKey'>, startup: () => SourceReadiness | Promise<SourceReadiness>, read?: typeof readSourceReadiness): Promise<SourceReadiness>;
