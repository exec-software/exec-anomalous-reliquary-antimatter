export interface McpServerConfig {
    id: string;
    name: string;
    command: string;
    args: string[];
    env?: Record<string, string>;
    enabled: boolean;
    /** Tools switched off by hand; everything else on the server is offered to the model. */
    disabledTools?: string[];
    /** Ships with Antimatter, so its command and args are managed rather than user-edited. */
    builtin?: boolean;
    createdAt: number;
}
/** Antimatter's own MCP server, built from mcp/ in this repository. */
export declare const BUILTIN_ID = "antimatter";
/**
 * Spawn stdio servers through Electron's own binary in Node mode: no system Node needed,
 * and it keeps working inside a packaged build.
 */
export declare const nodeCommand: () => string;
export declare const nodeEnv: (extra?: Record<string, string>) => {
    ELECTRON_RUN_AS_NODE: string;
};
/** The variables our own server and the Beholder coding server read for the working tree. */
export declare const WORKSPACE_ENV = "CODING_WORKSPACE_PATH";
export declare const ANTIMATTER_WORKSPACE_ENV = "ANTIMATTER_WORKSPACE";
export declare function builtinServer(workspace?: string): McpServerConfig;
/** First run: adopt the Beholder MCP servers already installed under ~/.beholder/mcp. */
export declare function discoverBeholderServers(): McpServerConfig[];
export declare const list: () => McpServerConfig[];
export declare const save: (server: McpServerConfig) => McpServerConfig;
export declare const remove: (id: string) => void;
export declare const update: (id: string, patch: Partial<McpServerConfig>) => McpServerConfig | null;
export declare const workspace: () => string;
/**
 * Points every server's file tools at `directory`. The value is read when a server is
 * spawned, so callers must reconnect for this to take effect.
 *
 * `confirmed` says whether a person chose this directory. Picking one in the composer is a
 * choice; the orchestrator aiming the tools at a workspace for an unattended run is not, and
 * must not silently license the next interactive turn to write there.
 */
export declare function setWorkspace(directory: string | null, confirmed?: boolean): string;
/** Records the current workspace as chosen, without moving it. */
export declare function confirmWorkspace(): string;
/** True when the directory the tools are pointed at is the one somebody nominated. */
export declare const workspaceConfirmed: () => boolean;
/**
 * Makes sure the store reflects what ships with this build: the built-in server is always
 * present with a current command and entrypoint, and anything installed on the machine is
 * adopted the first time we run. A user's enabled flag and per-tool choices are preserved.
 */
export declare function ensureSeeded(): McpServerConfig[];
export declare const storeLocation: () => string;
