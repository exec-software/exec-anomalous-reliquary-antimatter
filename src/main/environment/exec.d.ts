/**
 * Running what is in the editor.
 *
 * Through a pty rather than a pipe, for the same reason the terminal uses one: a test runner
 * that detects a TTY prints colour and progress, and one that does not prints a wall of plain
 * text with the interesting line buried in it. The cost is that output arrives as terminal
 * bytes, which is fine — the console pane is a terminal.
 *
 * One run at a time. Two concurrent runs of the same file racing over the same output pane is
 * not a feature anybody asked for, and a Stop button that has to ask which one is worse than
 * the limitation.
 */
export interface RunSpec {
    command: string;
    args: string[];
    cwd: string;
    /** Shown in the console header, so a run says what it is. */
    label: string;
}
export interface RunState {
    id: string;
    spec: RunSpec;
    startedAt: number;
    pid: number | null;
    exit: {
        code: number;
        signal?: number;
    } | null;
}
export interface ExecEvents {
    onData(id: string, data: string): void;
    onExit(id: string, exit: {
        code: number;
        signal?: number;
    }): void;
}
export declare const connect: (handlers: ExecEvents) => void;
/**
 * How to run a file, by extension.
 *
 * A guess, and presented as one: the toolbar shows the command and lets it be edited before
 * anything runs. Guessing wrong is then a visible, correctable thing rather than a mystery
 * failure, and a project with its own way of running is one edit away rather than unsupported.
 */
export declare function suggestCommand(relativePath: string, root: string): string;
/**
 * Splits a command line the way a shell would for the simple cases, so `python3 "my file.py"`
 * works without handing the whole string to a shell.
 */
export declare function splitCommand(line: string): {
    command: string;
    args: string[];
};
export declare const current: () => RunState | null;
export declare function start(spec: RunSpec, loadPty?: () => Promise<typeof import('node-pty')>): Promise<RunState>;
/** Sends input to the running process, so a program that prompts is not a dead end. */
export declare function write(data: string): void;
export declare function resize(cols: number, rows: number): void;
export declare function stop(): void;
export declare function shutdown(): void;
