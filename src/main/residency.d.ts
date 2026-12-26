import type { SourceKind } from './sourceStore';
/**
 * What a local engine is holding in memory, and putting it down again.
 *
 * Models load lazily and stay loaded. That is the right default — the alternative is paying the
 * load again on every turn — but it means a box with one card fills up with whatever has been
 * tried since the server started, and the only way back was to stop the server, which takes the
 * conversation, the agents and anything else pointed at it with it.
 *
 * Only some sources can answer this. A llama-server process is one model by construction and
 * ends when the process does; a hosted API has no memory of yours to free. Rather than guess,
 * a source that cannot say so reports `supported: false` and the Library simply does not offer
 * it — an Unload button that quietly does nothing is worse than no button.
 */
export type ResidencyState = 'live' | 'dead' | 'absent';
export interface ResidentModel {
    id: string;
    state: ResidencyState;
    /** Why a worker counts as dead, in the server's own words. */
    detail?: string;
    /** Host RSS. For a GPU-offloaded model the weights are in device memory and this is small. */
    hostBytes?: number;
    /**
     * Turns currently answering on this model, added by the main process rather than the server.
     * Only it can see them: an agent's turn and a paired phone's turn have no window of their own.
     */
    turns?: number;
}
export interface SourceResidency {
    sourceId: string;
    /** False when this kind of source has no notion of a resident model to report. */
    supported: boolean;
    /** Residency reporting alone does not promise an unload operation. */
    canUnload: boolean;
    unloadUnavailableReason?: string;
    /** Native runtimes refuse unloading during execution instead of terminating a worker. */
    unloadRequiresIdle?: boolean;
    models: ResidentModel[];
    /**
     * Device memory in use, as the server reports it for the whole card rather than per model.
     * Attributing it to one model would be a guess wearing a number's clothes.
     */
    vramBytes?: number;
    /** Set when the source could not be reached or answered with something unexpected. */
    error?: string;
}
/** Sources that keep models resident across requests and can be asked about it. */
export declare const reportsResidency: (kind?: SourceKind) => boolean;
export interface ResidencySource {
    id: string;
    baseUrl: string;
    apiKey?: string;
    kind?: SourceKind;
}
/** What one source is holding. An unreachable source reports the reason rather than nothing. */
export declare function readResidency(source: ResidencySource): Promise<SourceResidency>;
/**
 * Stop the worker serving one model and free what it holds.
 *
 * Idempotent on both connectors: unloading something that is not loaded succeeds quietly, which
 * is what makes "unload everything" safe to run against a list that may already be stale.
 */
export declare function unloadModel(source: ResidencySource, modelId: string): Promise<void>;
