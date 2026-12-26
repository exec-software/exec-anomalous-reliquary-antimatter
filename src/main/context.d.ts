import type { Message, ToolDefinition } from '../api/types';
import type { ModelProfile } from './modelProfiles';
export { CHARS_PER_TOKEN, estimateTokens, messageTokens, conversationTokens, toolDefinitionTokens } from '../api/tokenEstimate';
export interface FitResult {
    messages: Message[];
    /** How many of `messages` are the preserved opening, so a notice can be spliced after it. */
    headCount: number;
    /** How many messages were folded away; 0 when the whole conversation fit. */
    compacted: number;
    estimatedTokens: number;
    budgetTokens: number;
    /** Tokens the mandatory opening/current group exceed the budget by; zero in every normal fit. */
    overflowTokens: number;
    /** Whether the preferred conversational tail survived. It is a goal, never a reason to overflow. */
    minimumRecentMet: boolean;
    /** Set when the caller should summarize `dropped` and re-fit with the summary. */
    dropped: Message[];
}
/**
 * The room a prompt has: the window, less the reply, less the actual tools, less a safety margin.
 *
 * `boolean` is retained while call sites that discover tools after choosing a model migrate. It
 * cannot know the serialized toolset and therefore reserves none; callers with tools should pass
 * the definitions. The loop hands those definitions to its `fit` callback on every round.
 */
export declare function promptBudget(profile: ModelProfile, tools: boolean | readonly ToolDefinition[]): number;
/** Messages made by `compactionNotice`, including summaries inserted by the initial turn fit. */
export declare const isCompactionNotice: (message?: Message) => boolean;
/**
 * Drops from the middle until the conversation fits, keeping the opening and the most recent
 * exchanges. A tool result is never separated from the call it answers: an orphaned `role: tool`
 * message is a protocol error on most servers, not merely confusing.
 *
 * The opening is the system message, if there is one, plus the first user turn. The system
 * message has to survive at any length — it is what tells the model its tools are real, and a
 * long conversation is exactly when it is most likely to start doubting that.
 */
export declare function fitToBudget(messages: Message[], budgetTokens: number): FitResult;
/** The marker that stands in for what was dropped, so the model knows the gap is there. */
export declare const compactionNotice: (count: number, summary?: string) => Message;
/**
 * What happened in a span that is about to fall out of the window, written from the span itself.
 *
 * A bare "12 messages were dropped" is read by a model as an absence, and an absence is easily
 * read as "that was never done" — which is the failure this is for. A turn that had already
 * cloned an SDK compacted the proof, then reported the SDK as missing while it sat in the
 * directory it was told to work in, and went off to fetch it again.
 *
 * Each line is one call the conversation actually made, with the path or command it was given.
 * No inference runs: those calls are in the messages being dropped, so this costs nothing and
 * cannot be refused, be cut off, or invent a step that never happened. Lines already carried by
 * the marker this one replaces come through unchanged, so the account stays cumulative while
 * the window rolls.
 */
export declare function compactionDigest(dropped: readonly Message[]): string | undefined;
/**
 * Fit a conversation and insert its durable gap marker without letting that marker (or a model
 * summary) push the request back over budget. If a summary alone makes the preserved opening too
 * large, the compact generic marker wins: an optional summary is never permission to overflow.
 */
export declare function fitWithCompactionNotice(messages: Message[], budgetTokens: number, summary?: string): FitResult;
