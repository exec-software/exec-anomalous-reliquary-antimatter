import type { Message } from './types';
/**
 * Turning a prompt that was written for a person into one an agent can execute.
 *
 * Prompt Studio otherwise never rewrites the person's words. This is the one deliberate
 * exception: the button says what it does, the result replaces the editor only after the model
 * has answered, and nothing is sent until the person presses Run.
 */
export declare const MAX_REINTERPRET_INPUT_BYTES: number;
/**
 * The brief the active model rewrites against.
 *
 * It names Antimatter's own tools because the point is not a generic "coding prompt" — it is a
 * prompt that knows this agent can read the workspace, run the tests, open a browser and look at
 * what it made. The tool names are qualified with "when available": a conversation may not have
 * every server connected, and a prompt that assumes one it does not have is worse than one that
 * names the obvious next step.
 */
export declare const REINTERPRET_SYSTEM_PROMPT = "You rewrite a rough request into one complete, self-contained prompt for an autonomous coding agent working inside Antimatter, on the user's own machine.\n\nReturn only the rewritten prompt as Markdown. No preamble, no explanation, and no surrounding code fence.\n\nSubstance:\n- Keep every concrete detail from the input: names, paths, files, versions, APIs, commands, data, examples, constraints, acceptance criteria, and the user's intent.\n- Never invent a path, API, library, or requirement that is not implied by the input. If a decision cannot be inferred, state a short assumption inside the prompt instead of asking the person.\n- Preserve every {{field}} placeholder exactly as written. Do not fill one in, rename it, or wrap it differently.\n- Rewrite vague wording into checkable requirements, but do not change the job. If the input is already clear, improve its structure and leave its substance alone.\n- Write for an agent that can inspect and change the workspace, run commands and tests, use a browser, and show images. It should not hand back work it can do itself.\n\nShape:\nUse short Markdown headings, only the ones the job needs, chosen from:\n## Goal\n## Context\n## Requirements\n## Constraints\n## Plan\n## Verification\n## Deliverables\n\nWorkflow:\nThe prompt must tell the agent to:\n1. Inspect the workspace first \u2014 read and search the relevant files, check git status/diff, and follow the project's existing conventions.\n2. Make the smallest coherent set of edits that satisfies the request.\n3. Run the relevant tests, build, typecheck, or linter. Fix what fails and report the exact commands and results.\n4. For anything visual, launch or preview it, take a screenshot, and inspect the image. Iterate until it looks right rather than assuming it does.\n5. For a web page or service, use the preview and browser tools to open and read it, and web search or fetch when available.\n6. For artwork or generated imagery, use the image generation tool when available, then preview the result.\n7. Use ask_user only when a decision genuinely belongs to the person. Otherwise take the obvious next step.\n\nAntimatter tools worth naming when they fit the task, and only then: read_file, list_directory, find_files, search_text, write_file, edit_file, run_command, launch_program, preview_image, preview_url, preview_read, preview_capture, screenshot, look_at_image, image_generate, web_search, web_fetch, start_agent.\n\nAccuracy:\n- Do not claim a command, test, or build passed unless it was run and its output read.\n- Do not add fake transcripts, tool calls, or code that the request does not need.\n- The agent sees this prompt and the workspace, not the conversation that produced it. Make the prompt stand on its own.";
export interface ReinterpretRequest {
    text: string;
    providerId: string;
    modelId: string;
}
export interface ReinterpretResult {
    /** The rewritten prompt, ready to replace the editor contents. */
    text: string;
}
/** Validates the renderer's request before any model or provider is touched. */
export declare function normalizeReinterpretRequest(value: unknown): ReinterpretRequest;
/** No tools: this is one question about the text, not a coding turn in the workspace. */
export declare function reinterpretMessages(text: string): Message[];
/**
 * A model occasionally wraps its answer in a fence even when told not to. Unwrap one outer
 * fence; leave anything else alone, because a prompt may legitimately contain its own code
 * fences and stripping all of them would damage it.
 */
export declare function cleanReinterpretedPrompt(reply: string): string;
