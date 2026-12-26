import { type NativeDebugSpec } from './nativeDebug';
export type { NativeDebugSpec } from './nativeDebug';
export declare const debuggable: (path: string) => boolean;
export interface Frame {
    id: string;
    name: string;
    /** Workspace-relative when the file is inside the root, absolute when it is not. */
    file: string;
    line: number;
    column: number;
}
export interface Variable {
    name: string;
    value: string;
    type: string;
}
export interface Breakpoint {
    file: string;
    line: number;
}
export type DebugPhase = 'starting' | 'running' | 'paused' | 'stopped';
export interface DebugState {
    phase: DebugPhase;
    reason: string | null;
    frames: Frame[];
    variables: Variable[];
    /** Where breakpoints actually landed: V8 moves them to the next executable line. */
    resolved: Breakpoint[];
    error: string | null;
    selectedFrameId?: string;
}
export interface DebugEvents {
    onState(state: DebugState): void;
    onData(data: string): void;
    onExit(exit: {
        code: number;
        signal?: number;
    }): void;
}
export declare const connect: (handlers: DebugEvents) => void;
export declare const state: () => DebugState;
export interface DebugSpec {
    /** Absolute path of the file to run. */
    file: string;
    root: string;
    breakpoints: Breakpoint[];
    /** Arguments after the script, for a program that takes some. */
    args?: string[];
    /** Explicit SDK chosen in Antimatter's Ny settings; discovery is used when omitted. */
    nySdkPath?: string;
    /** Manifest selected within the open workspace; resolved again before compilation. */
    nilProjectPath?: string;
}
/** Called only with a verified artifact from the authorized native project build adapter. */
export declare function startNative(spec: NativeDebugSpec): Promise<DebugState>;
export declare function start(spec: DebugSpec): Promise<DebugState>;
/**
 * Sets every breakpoint from scratch and reports where they landed. V8 moves a breakpoint to the
 * next executable line, which is why the UI draws the resolved position rather than the asked-for
 * one — a marker sitting on a blank line that never fires is a bug report waiting to happen.
 */
export declare function applyBreakpoints(breakpoints: Breakpoint[]): Promise<Breakpoint[]>;
export declare const resume: () => Promise<DebugState>;
export declare const stepOver: () => Promise<DebugState>;
export declare const stepInto: () => Promise<DebugState>;
export declare const stepOut: () => Promise<DebugState>;
export declare function pause(): Promise<DebugState>;
export declare function selectFrame(frameId: string): Promise<DebugState>;
/** Evaluates an expression in the frame we are stopped in — the point of stopping there. */
export declare function evaluate(expression: string, frameId?: string): Promise<string>;
export declare function stop(): Promise<void>;
