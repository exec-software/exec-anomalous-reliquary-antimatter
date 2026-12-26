import type { Breakpoint, DebugEvents, DebugState } from './debug';
export interface NativeDebugSpec {
    root: string;
    /** Verified Cargo/CMake artifact and its application-owned build directory. */
    program: string;
    buildDirectory: string;
    debuggerPath: string;
    args?: string[];
    breakpoints: Breakpoint[];
}
/** LLDB's stdio adapter, with DAP launch/configuration ordering and per-stop thread identity. */
export declare class NativeDebugSession {
    private readonly spec;
    private readonly events;
    state: DebugState;
    private client;
    private ended;
    private exitReported;
    private inspection;
    private threadId;
    private root;
    private sources;
    private desiredBreakpoints;
    private breakpointUpdate;
    private configured;
    private initialized;
    private initializeWaiter;
    private pauseWaiters;
    private breakpointIds;
    constructor(spec: NativeDebugSpec, events: DebugEvents);
    start(): Promise<DebugState>;
    stop(): Promise<void>;
    pause(): Promise<DebugState>;
    step(command: 'continue' | 'next' | 'stepIn' | 'stepOut'): Promise<DebugState>;
    selectFrame(frameId: string): Promise<DebugState>;
    evaluate(expression: string, frameId?: string): Promise<string>;
    applyBreakpoints(breakpoints: Breakpoint[]): Promise<Breakpoint[]>;
    private request;
    private frame;
    private display;
    private activeThread;
    private replaceBreakpoints;
    private onEvent;
    private running;
    private inspect;
    private locals;
    private waitInitialized;
    private waitForPause;
    private settlePause;
    private publish;
    private reportExit;
    private finish;
}
