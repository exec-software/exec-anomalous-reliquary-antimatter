/**
 * Carrying on a turn a smaller model has put down rather than finished.
 *
 * A 30B model asked to do a large job will do a great deal of it and then stop in the middle,
 * usually in the most recognisable way there is: it writes what it is about to do next and then
 * ends its reply. "Now let me wire the processor up to the controller:" — and nothing. There was
 * no error, the round ceiling was nowhere near, and the tools all worked. It simply stopped, and
 * the turn ends, and the person types "continue", and it carries on for another ten minutes.
 *
 * Deciding that from the text is a guess, so the rules here are deliberately narrow: the turn
 * must already have been working (it ran tools), the reply must have made no tool call, and it
 * must end on an announcement of a next step rather than on an account of a finished one. Every
 * nudge is counted against a ceiling the person sets, so a model that never gets anywhere costs
 * a known number of replies instead of an open-ended number.
 */
export interface AutoContinueSettings {
    enabled: boolean;
    /** How many times one turn may be carried on. Zero disables it as surely as `enabled: false`. */
    maxContinues: number;
    /** Also carry on a turn that was cut off by the tool-loop round ceiling. */
    onRoundLimit: boolean;
}
export declare const DEFAULT_AUTO_CONTINUE: AutoContinueSettings;
/**
 * Bounded so a stored or remote value cannot turn one turn into an unbounded series of them.
 *
 * It was 10, which is a ceiling on the wrong thing. The allowance is shared with the round-limit
 * extension, so a turn doing real work spends it on rounds it was always going to need: carbon
 * 43b94a71 ran a single turn to 101 rounds of tool calls, and reaching 64 cost it one of the ten
 * before a single mid-work stop had happened. A model that can hold a chain together for hours —
 * Laguna-s 2.1 has run whole evenings here — is not the case this number was protecting against.
 * It is high enough now to be a backstop rather than a budget, and the person still sets it.
 */
export declare const MAX_CONTINUES_CEILING = 50;
export declare function normalizeAutoContinue(value: unknown): AutoContinueSettings;
/**
 * Whether a reply that called no tool reads as a stopping point rather than an answer.
 *
 * The last non-empty line carries the verdict. A reply that ends on a heading, a bullet list of
 * what was delivered, or a closing sentence is finished work, however much is left in the wider
 * job; the person is the one who decides whether to ask for more of that.
 */
export declare function stoppedMidWork(text: string): boolean;
/**
 * Why a turn is being carried on, which is what the transcript and the carbon record.
 *
 * The last two are not decided here and are not subject to these settings. A reply the output lid
 * cut off mid-deliberation (`ran-out-thinking`) and a reply that held its whole answer inside its
 * thinking and then ended (`thought-without-answering`) are both a model that wrote no answer at
 * all, which is not a model choosing to stop, so there is nothing to guess at. The loop owns them
 * — see RAN_OUT_THINKING and THOUGHT_WITHOUT_ANSWERING there — and reports them through the same
 * channel so one reader covers every reason a turn went round again.
 */
export type AutoContinueReason = 'stopped-mid-work' | 'round-limit' | 'ran-out-thinking' | 'thought-without-answering';
export declare const AUTO_CONTINUE_NUDGE: Record<Exclude<AutoContinueReason, 'ran-out-thinking' | 'thought-without-answering'>, string>;
/**
 * The decision, kept away from the loop so it can be read and tested on its own.
 *
 * `used` is how many times this turn has already been carried on, so exhausting the allowance
 * ends the turn in the ordinary way rather than quietly looping.
 */
export declare function shouldAutoContinue(settings: AutoContinueSettings, input: {
    reason: AutoContinueReason;
    used: number;
    /** Tool calls this turn actually executed. A turn that ran none was never mid-work. */
    executedToolCalls: number;
    /** The reply's text; only consulted for a turn that stopped without calling a tool. */
    content: string;
}): boolean;
