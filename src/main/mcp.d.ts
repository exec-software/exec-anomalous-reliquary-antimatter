import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { type TurnToolContext } from '../api/toolArguments';
import type { McpServerConfig } from './mcpStore';
export interface McpTool {
    name: string;
    description: string;
    inputSchema: Record<string, unknown>;
    annotations?: {
        title?: string;
        readOnlyHint?: boolean;
        destructiveHint?: boolean;
        idempotentHint?: boolean;
        openWorldHint?: boolean;
    };
    enabled: boolean;
}
export interface McpServerStatus {
    id: string;
    name: string;
    enabled: boolean;
    connected: boolean;
    connecting: boolean;
    error: string | null;
    serverInfo: {
        name?: string;
        version?: string;
    } | null;
    tools: McpTool[];
}
export interface McpConnectionError {
    serverId: string;
    serverName: string;
    message: string;
}
export interface ManagedMcpServerConfig extends McpServerConfig {
    fingerprint?: string;
}
export declare const MANAGED_SERVER_PREFIX = "plugin.";
/** Derived from the explicitly reviewed extension registry, never persisted in mcpStore. */
export declare function configureManagedServers(provider: () => readonly ManagedMcpServerConfig[]): void;
export declare const statuses: () => McpServerStatus[];
export declare function readTools(client: Pick<Client, 'listTools'>): Promise<McpTool[]>;
/** Third-party servers get the SDK safe set; our own coding server gets the developer environment. */
export declare function childEnvironment(config: Pick<McpServerConfig, 'builtin' | 'env'>, workspace: string, parent?: NodeJS.ProcessEnv, safe?: Record<string, string>): Record<string, string>;
export declare function connect(id: string, workspaceOverride?: string): Promise<McpServerStatus>;
export declare function disconnect(id: string): Promise<McpServerStatus | null>;
/**
 * Connects all enabled configs. Kept separate from the store so the important invariant is
 * testable: existing sessions must still reach connect(), which owns workspace retargeting.
 */
export declare function connectEnabledServers(configs: Pick<McpServerConfig, 'id' | 'enabled'>[], workspaceOverride: string | undefined, connectServer: (id: string, workspaceOverride?: string) => Promise<unknown>): Promise<void>;
/** Connects every enabled server, in parallel; failures land in each server's status. */
export declare function connectEnabled(workspaceOverride?: string): Promise<McpServerStatus[]>;
export declare function refresh(id: string): Promise<McpServerStatus | null>;
/** Called under the app's MCP-control lease after enabling, disabling, or reviewing plugins. */
export declare function reconcileManagedServers(): Promise<void>;
export interface ToolCallResult {
    ok: boolean;
    text: string;
    raw?: unknown;
    /** False when no live transport existed, rather than a connected tool returning an error. */
    attempted?: boolean;
    /**
     * What this call put in front of the person, when it put anything there.
     *
     * Carried rather than described, because the transcript has to find it again: the Preview
     * section is rebuilt from the calls a conversation made, and a screenshot that took the
     * default path never mentioned that path in its arguments. Reading it back out of the
     * result's prose worked until the prose was reworded.
     */
    preview?: {
        kind: 'image' | 'page';
        target: string;
        title: string;
        workspace?: string;
    };
}
interface ToolTransportOptions {
    signal?: AbortSignal;
    timeoutMs?: number;
    /** Internal precondition for a salvaged, truncated first write. Never advertised to a model. */
    createOnly?: boolean;
    /**
     * Who is writing, so local file history can be joined to the carbon that explains it. Never
     * advertised to a model, and only reaching the bundled tools that change files.
     */
    history?: TurnToolContext;
}
export declare function toolArgumentsForTransport(serverId: string, toolName: string, args: Record<string, unknown>, createOnly?: boolean, history?: TurnToolContext): Record<string, unknown>;
type BuiltinToolHandler = (toolName: string, args: Record<string, unknown>, options?: ToolTransportOptions,
/** Which turn is calling, for a handler whose work is attributed to one. */
turn?: TurnToolContext) => Promise<string>;
export declare function registerBuiltinTool(toolName: string, handler: BuiltinToolHandler): void;
export declare function callTool(serverId: string, toolName: string, args: Record<string, unknown>, options?: ToolTransportOptions): Promise<ToolCallResult>;
/** Every tool the model may use right now: enabled tools on connected, enabled servers. */
export declare function enabledTools(): {
    serverId: string;
    serverName: string;
    tool: McpTool;
}[];
/**
 * An isolated tool runtime for one chat/agent workspace. Each concurrent run owns its stdio
 * children, so configured orchestrator concurrency is real and no process can be retargeted by
 * a different run between tool calls.
 */
export interface WorkspaceRuntime {
    enabledTools(): {
        serverId: string;
        serverName: string;
        tool: McpTool;
    }[];
    callTool(serverId: string, toolName: string, args: Record<string, unknown>, options?: ToolTransportOptions): Promise<ToolCallResult>;
    connectionErrors(): McpConnectionError[];
    shutdown(): Promise<void>;
}
export declare function createWorkspaceRuntime(workspace: string, signal?: AbortSignal): Promise<WorkspaceRuntime>;
export declare function shutdown(): Promise<void>;
export {};
