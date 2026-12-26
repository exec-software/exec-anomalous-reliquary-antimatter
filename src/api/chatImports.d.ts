export type ExternalChatImportSource = 'claude' | 'codex' | 'opencode';
export type ChatImportSource = ExternalChatImportSource | 'antimatter';
export type ChatImportFormat = 'claude-export' | 'claude-code' | 'codex-rollout' | 'opencode-export' | 'antimatter-snapshot';
export interface ImportedChatOrigin {
    source: ChatImportSource;
    format: ChatImportFormat;
    externalId: string;
    importedAt: number;
}
export interface ChatImportCandidate {
    id: string;
    source: ChatImportSource;
    format: ChatImportFormat;
    title: string;
    createdAt: number;
    messageCount: number;
    toolCount: number;
    hasTextDraft?: boolean;
    pinned?: boolean;
    messagePinCount?: number;
    alreadyImported: boolean;
}
export interface ChatImportPreview {
    batchId: string;
    expiresAt: number;
    candidates: ChatImportCandidate[];
    warnings: string[];
    fileCount: number;
}
export interface ChatImportResult {
    importedThreadIds: string[];
    skipped: number;
    sidebarRevision?: number;
    sidebarPending?: boolean;
}
export interface ChatImportsAPI {
    choose(options: {
        source: ChatImportSource;
        mode: 'files' | 'folder';
    }): Promise<ChatImportPreview | null>;
    chooseSidebar(batchId: string): Promise<boolean>;
    commit(options: {
        batchId: string;
        ids: string[];
        projectId: string;
        restoreProjectGroups?: boolean;
    }): Promise<ChatImportResult>;
    discard(batchId: string): Promise<void>;
}
