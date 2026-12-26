/**
 * A project's own instructions: the AGENTS.md (or CLAUDE.md) its people wrote for anyone working
 * in it.
 *
 * These are not notes Antimatter keeps. They are checked in, they are the same for every tool and
 * every person, and several of the repositories Antimatter works in already have one — saying
 * which machine a benchmark runs on, which version scheme a commit follows, which service must
 * never be stopped. A model that never reads them breaks those rules on its first turn.
 *
 * AGENTS.md is the shared convention and wins. CLAUDE.md is read only in a directory without one,
 * because where both exist the CLAUDE.md is usually a single line pointing at the AGENTS.md.
 *
 * Read from the top of the repository down to the workspace, each directory's file after its
 * parent's, so the most specific instructions come last. Outside a repository only the workspace
 * itself is read: a directory above it is not something anyone chose to work in.
 */
export declare const INSTRUCTION_FILES: readonly ["AGENTS.md", "CLAUDE.md"];
/** Codex stops at 32 KiB of project instructions by default; this matches it. */
export declare const MAX_INSTRUCTION_CHARS: number;
/**
 * How much of a prompt the instructions may take: a quarter of what it has room for, up to the
 * 32 KiB above. A 17 KB AGENTS.md is nothing to a 262k window, and a third of a 32k one's prompt.
 *
 * In whole KiB, because a conversation keeps its context only while this stays the same (see
 * context.ts), and the budget it comes from moves a little whenever the offered tools do.
 */
export declare const instructionAllowance: (budgetTokens: number) => number;
export interface InstructionFile {
    /** Absolute path. */
    path: string;
    /** Relative to the top of the repository, or the file name outside one. */
    label: string;
    /** What is read into the prompt: the whole file, unless the allowance ran out part way. */
    content: string;
    /** The whole file's length in characters (in bytes, for one too big to read at all). */
    length: number;
}
/**
 * The instruction files for a workspace, fitted to `allowance` characters between them.
 *
 * The allowance is spent outermost first, as Codex spends it. The file that crosses it is cut,
 * and any after that are still listed with nothing read, so the model can be told they exist.
 */
export declare function instructionFiles(workspace: string, allowance?: number): InstructionFile[];
