import type { Breakpoint, DebugEvents, DebugSpec, DebugState } from './debug';
/** Ny's VM DAP runs source-mapped NIL, never an approximation or native executable attach. */
export declare class NyDebugSession {
    private readonly spec;
    private readonly events;
    state: DebugState;
    private readonly controller;
    private client;
    private directory;
    private ended;
    private exitReported;
    private sources;
    private inspection;
    private pauseWaiters;
    private breakpointUpdate;
    private desiredBreakpoints;
    constructor(spec: DebugSpec, events: DebugEvents);
    start(): Promise<DebugState>;
    stop(): Promise<void>;
    pause(): Promise<DebugState>;
    step(command: 'continue' | 'next' | 'stepIn' | 'stepOut'): Promise<DebugState>;
    selectFrame(frameId: string): Promise<DebugState>;
    evaluate(expression: string, frameId?: string): Promise<string>;
    applyBreakpoints(breakpoints: Breakpoint[]): Promise<Breakpoint[]>;
    private frame;
    private request;
    private replaceBreakpoints;
    private onEvent;
    private inspect;
    private locals;
    private waitForPause;
    private settlePause;
    private publish;
    private reportExit;
    private finish;
    private cleanup;
}
