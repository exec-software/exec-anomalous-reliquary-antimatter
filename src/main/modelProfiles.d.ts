import { type ModelWorkloadsView, type WorkloadSettings } from '../api/modelWorkloads';
import type { Model, ThinkingLevel } from '../api/types';
/**
 * What each model can actually hold.
 *
 * Antimatter used to send `max_tokens: 4096` to everything and never think about the context
 * window at all, which is wrong in both directions: it caps a model that could write far more,
 * and it says nothing about the input side, so a long conversation silently overflows whatever
 * the server's real limit is.
 *
 * A profile is per model, not per app. It is resolved from the most specific thing that knows:
 *
 *   override   what you set by hand in Settings
 *   server     what the server reported when the source was probed — the only authority
 *   known      a table of published windows, matched on the model id
 *   default    a deliberately small, safe guess for a model nobody recognises
 *
 * A separately reported execution cap bounds all of these, including an override. The source
 * is carried through to the UI so a number nobody verified never looks like one that was measured.
 */
export type ProfileSource = 'override' | 'server' | 'known' | 'default';
export interface ModelProfile {
    thinkingLevel: ThinkingLevel;
    modelId: string;
    /** Optional model-specific standing brief, composed before Antimatter's safety grounding. */
    instructions?: string;
    /** Total tokens the model can attend to, prompt plus completion. */
    contextTokens: number;
    /** Server's hard evaluated-position cap; prompt estimates do not establish exact admission. */
    maxEvaluatedTokens?: number;
    /** Ceiling on one reply. Never more than a sensible slice of the window. */
    maxOutputTokens: number;
    /** The most tool calls one reply of this model's may ask for at once. */
    maxToolCallsPerMessage: number;
    contextSource: ProfileSource;
    outputSource: ProfileSource;
    toolCallSource: ProfileSource;
    /** Summarize what is about to fall out of the window rather than dropping it. */
    compaction: 'summarize' | 'drop';
}
/**
 * The settings a workload applies. Kept as an alias of the shared type so the renderer, the
 * store and the IPC validators all agree on one shape — see ADR 0001.
 */
export type ProfileOverride = WorkloadSettings;
/** A smaller engine allocation must leave prompt space as well as fit the completion itself. */
export declare function withEngineContext(profile: ModelProfile, contextLimit: number | null): ModelProfile;
export declare const useConfigPath: (path: string) => void;
export interface ResolveInput {
    providerId: string;
    modelId: string;
    /** What the source reported for this model when it was last probed, if anything. */
    serverContextTokens?: number | null;
    /** Fixed execution storage reported by the server, independent of curated context metadata. */
    serverMaxEvaluatedTokens?: number | null;
    /**
     * Which workload to resolve. Absent, or naming one that is gone, falls back to the model's
     * default — a conversation whose workload was deleted keeps answering rather than breaking.
     */
    workloadId?: string;
}
export declare function resolve({ providerId, modelId, serverContextTokens, serverMaxEvaluatedTokens, workloadId }: ResolveInput): ModelProfile;
/** Effective server profile for an exact source catalog and model; never use for editable preferences. */
export declare function resolveSourceProfile(models: readonly Model[], providerId: string, modelId: string, workloadId?: string): ModelProfile;
/** Whether a chosen workload still exists, so a caller can say so rather than silently differ. */
export declare const hasWorkload: (providerId: string, modelId: string, workloadId: string) => boolean;
/** Merge into the default workload, creating it when the model has none yet. */
export declare function setOverride(providerId: string, modelId: string, patch: ProfileOverride | null): void;
export declare const listWorkloads: (providerId: string, modelId: string) => ModelWorkloadsView;
export declare function createWorkload(providerId: string, modelId: string, input: {
    name: unknown;
    description?: unknown;
    settings?: unknown;
}): ModelWorkloadsView;
export declare function updateWorkload(providerId: string, modelId: string, id: unknown, patch: {
    name?: unknown;
    description?: unknown;
    settings?: unknown;
}): ModelWorkloadsView;
export declare function removeWorkload(providerId: string, modelId: string, id: unknown): ModelWorkloadsView;
export declare function setDefaultWorkload(providerId: string, modelId: string, id: unknown): ModelWorkloadsView;
/**
 * The effective override per model — each model's default-workload settings, keyed as the v1
 * store was. Kept because it is the honest answer to "what has been set by hand", and because
 * the privacy test uses it to prove a migrated store resolves to what it did before.
 */
export declare const overrides: () => Record<string, WorkloadSettings>;
/** Every model's workloads, for diagnostics and tests. */
export declare const storedModels: () => Record<string, ModelWorkloadsView>;
export declare const storeLocation: () => string;
