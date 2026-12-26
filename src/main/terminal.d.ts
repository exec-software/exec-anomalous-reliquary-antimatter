import type { ToolCallResult } from './mcp';
/** User shells and approved agent commands share a surface, never a shell process. */
export interface SessionInfo {
    id: string;
    shell: string;
    cwd: string;
    cols: number;
    rows: number;
    startedAt: number;
    exit: {
        code: number;
        signal?: number;
    } | null;
    kind?: 'shell' | 'command';
    command?: string;
    /** Set on the command event when the command will prompt locally (sudo) and so must be shown. */
    needsInput?: boolean;
    runId?: string;
    threadId?: string;
    activityId?: string;
    /** Any user input makes all command output private to the terminal. */
    privateInput?: boolean;
}
export interface TerminalEvents {
    /** offset is the absolute end offset in UTF-16 characters, including trimmed history. */
    onData(id: string, data: string, offset?: number): void;
    onExit(id: string, exit: {
        code: number;
        signal?: number;
    }): void;
    onCommand?(info: SessionInfo): void;
}
export interface RunCommandOptions {
    command: string;
    cwd: string;
    timeoutMs: number;
    signal?: AbortSignal;
    runId?: string;
    threadId?: string;
    activityId?: string;
    /**
     * Extra environment for this one command, merged over the inherited shell environment.
     *
     * This is how a Vault credential reaches a command the model wrote without the model ever
     * holding it (src/main/vault/grants.ts). It is deliberately the environment and not the command
     * line: on Linux `/proc/<pid>/cmdline` is world readable, while `/proc/<pid>/environ` is not.
     */
    env?: Record<string, string>;
}
type PtyModule = Pick<typeof import('node-pty'), 'spawn'>;
/** Injectable native boundary: tests never open a terminal or ask for real credentials. */
export interface TerminalDependencies {
    loadPty?(): Promise<PtyModule>;
    killProcessGroup?(pid: number, signal: NodeJS.Signals): void;
}
export declare function createTerminalManager(dependencies?: TerminalDependencies): {
    connect: (handlers: TerminalEvents) => void;
    create: (options: {
        cwd?: string | null;
        cols?: number;
        rows?: number;
    }) => Promise<SessionInfo>;
    runCommand: (options: RunCommandOptions) => Promise<ToolCallResult>;
    list: () => SessionInfo[];
    history: (id: string) => string;
    snapshot: (id: string) => {
        data: string;
        offset: number;
    };
    write: (id: string, data: string) => void;
    resize: (id: string, cols: number, rows: number) => void;
    kill: (id: string) => void;
    shutdown: () => void;
};
export declare const connect: (handlers: TerminalEvents) => void, create: (options: {
    cwd?: string | null;
    cols?: number;
    rows?: number;
}) => Promise<SessionInfo>, runCommand: (options: RunCommandOptions) => Promise<ToolCallResult>, list: () => SessionInfo[], history: (id: string) => string, snapshot: (id: string) => {
    data: string;
    offset: number;
}, write: (id: string, data: string) => void, resize: (id: string, cols: number, rows: number) => void, kill: (id: string) => void, shutdown: () => void;
export {};
