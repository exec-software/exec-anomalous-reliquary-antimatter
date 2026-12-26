import { type ChildProcessWithoutNullStreams } from 'node:child_process';
export interface DapMessage {
    type: string;
    seq?: number;
    request_seq?: number;
    command?: string;
    success?: boolean;
    message?: string;
    event?: string;
    body?: any;
}
/** Byte framing matters: a UTF-8 source path is not its JavaScript string length. */
export declare class DapReader {
    private buffer;
    private length;
    push(chunk: Buffer): DapMessage[];
}
export interface DapHandlers {
    event(message: DapMessage): void;
    error(error: Error): void;
    stderr(data: string): void;
    exit(code: number | null, signal: NodeJS.Signals | null): void;
}
/** One owned adapter process. Every outstanding request settles on timeout or process exit. */
export declare class DapClient {
    private handlers;
    readonly child: ChildProcessWithoutNullStreams;
    private nextId;
    private closed;
    private pending;
    constructor(executable: string, cwd: string, handlers: DapHandlers, args?: readonly string[]);
    request(command: string, args?: Record<string, unknown>, timeoutMs?: number): Promise<any>;
    close(): void;
    private fail;
    private rejectPending;
}
