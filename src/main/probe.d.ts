import type { Model, WireProtocol } from '../api/types';
export interface ProbedModel extends Model {
    /** beholdd reports whether a model is currently resident; other servers omit it. */
    loaded?: boolean;
    /**
     * Whether this model can be shown a picture.
     *
     * llama.cpp says so in two places and neither is guaranteed: `capabilities` on the model entry
     * lists "vision" once a projector is loaded, and `/props` reports `modalities.vision`. Undefined
     * means the server did not say, which is not the same as "no" — beholdd v1 proxies the model
     * list from llama-server but serves neither field itself.
     */
    vision?: boolean;
}
export interface ProbeResult {
    ok: boolean;
    latencyMs: number;
    models: ProbedModel[];
    error?: string;
}
export declare function discoverableConversationModel(modelId: string, protocol: WireProtocol): boolean;
/** Applies connector eligibility without mutating the truthful catalog returned by the caller. */
export declare function discoverableConversationModels<T extends Model>(protocol: WireProtocol, models: T[]): T[];
/**
 * The durable part of a model observation.
 *
 * `loaded` is a point-in-time server status and must not become source configuration. Discovered
 * context and capability metadata follow later server observations, including an explicit
 * `vision: false` (which is stronger than not saying). A value explicitly curated in the Model
 * Library is the exception: refreshes must not silently replace the user's declared contract.
 * Execution caps are separate server facts: explicit numbers or null replace them regardless
 * of a curated context window. Omission is an incomplete observation and retains the prior cap.
 */
export declare function persistedModel(model: ProbedModel, previous?: Model): Model;
/**
 * Add models newly observed on a source, refresh durable metadata on IDs already configured, and
 * drop discovered IDs the source has stopped listing.
 *
 * Adoption used to be purely additive, so that a starting or curated server could not empty the
 * user's picker. The cost of never removing anything was a picker that accumulated ids which had
 * once been listed and were no longer servable. beholdd reports its *loaded engine* alongside its
 * configured models, so probing while a model happened to be loaded adopted that engine's alias —
 * `MiMo-V2.6-Flash-RL-MXFP4` beside the real `mimo-v26-flash` — and the alias then stayed in the
 * catalog forever, selectable, pinnable and remembered across restarts, while resolving on the
 * server only for as long as that engine stayed up. Picking it later produced a turn the source
 * could not serve; on a server with a default model it produced something worse, an answer from a
 * different model under the chosen model's name.
 *
 * For an OpenAI-compatible source the model list *is* the catalog: an id it does not list is an id
 * it will not serve. So a previously discovered id that is absent from a successful observation is
 * removed. Two things are never removed — a model the user declared by hand, which is precisely the
 * case of a server that serves more than it advertises, and everything at all when the observation
 * is empty, since one odd answer should not empty a picker. Both callers additionally require the
 * probe to have succeeded before any of this runs.
 */
export declare function mergeProbedModels(configured: Model[], observed: ProbedModel[]): Model[];
/**
 * Asks a source what it is serving. All supported connectors expose `GET {baseUrl}/models`, but
 * Anthropic authenticates that request with its own header and API-version contract.
 */
export declare function probeSource(baseUrl: string, apiKey?: string, protocol?: WireProtocol, timeoutMs?: number): Promise<ProbeResult>;
/**
 * Whether the model a source has loaded can be shown a picture, asked of the server itself.
 *
 * llama.cpp answers `GET /props` with `modalities.vision`, which is the only honest answer to
 * "can this see" — it is true exactly when a projector was loaded, so it follows the running
 * process rather than a guess from the model's name. The endpoint sits at the server root, not
 * under /v1, and a source that does not serve it (beholdd, Ollama, OpenAI) reports undefined
 * rather than false: not knowing is not the same as knowing it cannot.
 */
export declare function probeVision(baseUrl: string, apiKey?: string, timeoutMs?: number): Promise<boolean | undefined>;
