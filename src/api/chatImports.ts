// External histories get sidebar groups. A v55 migration keeps its original project placement.
export const CHAT_IMPORT_SOURCES = ['claude', 'codex', 'opencode', 'cursor', 'antigravity', 'gemini'] as const;
export type ExternalChatImportSource = typeof CHAT_IMPORT_SOURCES[number];
export type ChatImportSource = ExternalChatImportSource | 'antimatter';
export type DefaultChatImportSource = Exclude<ExternalChatImportSource, 'opencode'>;

export const CHAT_IMPORT_LABELS: Record<ChatImportSource, string> = {
  claude: 'Claude',
  codex: 'Codex',
  opencode: 'OpenCode',
  cursor: 'Cursor',
  antigravity: 'Antigravity',
  gemini: 'Gemini CLI',
  antimatter: 'Antimatter v55',
};

export const CHAT_IMPORT_FORMATS = {
  'claude-export': { source: 'claude', label: 'Claude export' },
  'claude-code': { source: 'claude', label: 'Claude Code' },
  'codex-rollout': { source: 'codex', label: 'Codex session' },
  'opencode-export': { source: 'opencode', label: 'OpenCode export' },
  'cursor-jsonl': { source: 'cursor', label: 'Cursor agent transcript' },
  'cursor-markdown': { source: 'cursor', label: 'Cursor export' },
  'antigravity-jsonl': { source: 'antigravity', label: 'Antigravity transcript' },
  'gemini-session': { source: 'gemini', label: 'Gemini CLI session' },
  'antimatter-snapshot': { source: 'antimatter', label: 'Antimatter v55 snapshot' },
} as const satisfies Record<string, { source: ChatImportSource; label: string }>;
export type ChatImportFormat = keyof typeof CHAT_IMPORT_FORMATS;

export const CHAT_IMPORT_EXTENSIONS: Record<ExternalChatImportSource, readonly string[]> = {
  claude: ['json', 'jsonl'],
  codex: ['jsonl'],
  opencode: ['json'],
  cursor: ['md', 'jsonl'],
  antigravity: ['jsonl'],
  gemini: ['json', 'jsonl'],
};

export function isExternalChatImportSource(value: unknown): value is ExternalChatImportSource {
  return typeof value === 'string' && Object.hasOwn(CHAT_IMPORT_EXTENSIONS, value);
}

export function isDefaultChatImportSource(value: unknown): value is DefaultChatImportSource {
  return isExternalChatImportSource(value) && value !== 'opencode';
}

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
    /** The desktop asks for permission before reading any local sessions. */
    chooseDefaults?(source: DefaultChatImportSource): Promise<ChatImportPreview | null>;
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
