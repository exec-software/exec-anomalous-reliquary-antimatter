export type NyTool = 'compiler' | 'interpreter' | 'lsp' | 'debugger' | 'builder';
export interface NyToolchainOptions {
    sdkPath?: string;
    environment?: NodeJS.ProcessEnv;
    homeDirectory?: string;
    /** Antimatter's application directory, for a sibling Ny checkout. */
    appDirectory?: string;
}
export interface NyToolchain {
    sdkPath: string | null;
    compiler: string | null;
    interpreter: string | null;
    lsp: string | null;
    debugger: string | null;
    builder: string | null;
    family: 'nil' | 'ny' | null;
    source: string | null;
    error: string | null;
}
/** Resolve a single coherent SDK, never splice compiler/runtime versions from different installs. */
export declare function resolveNyToolchain(root: string, options?: NyToolchainOptions): NyToolchain;
export declare function requireNyTool(root: string, tool: NyTool, options?: NyToolchainOptions): string;
/** Argument vectors: source paths, including spaces and shell metacharacters, remain literal. */
export declare function nyCompileArgs(source: string, output: string, options?: {
    debugInfo?: boolean;
    sdkPath?: string;
    noStdlib?: boolean;
    includePaths?: readonly string[];
}): string[];
