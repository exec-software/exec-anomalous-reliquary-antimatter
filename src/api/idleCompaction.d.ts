export interface IdleCompactionPreferences {
    enabled: boolean;
    idleMinutes: number;
    minimumTokens: number;
}
export interface IdleCompactionState {
    preferences: IdleCompactionPreferences;
    phase: 'off' | 'waiting' | 'running' | 'complete' | 'error';
    threadId: string | null;
    lastCompletedAt: number | null;
    lastCompactedMessages: number;
    error: string | null;
}
export interface IdleCompactionAPI {
    get(): Promise<IdleCompactionState>;
    update(patch: Partial<IdleCompactionPreferences>): Promise<IdleCompactionState>;
    activity(threadId: string | null): Promise<void>;
    onChanged(listener: (state: IdleCompactionState) => void): () => void;
}
export declare const DEFAULT_IDLE_COMPACTION: Readonly<IdleCompactionPreferences>;
export declare function validateIdleCompactionPatch(value: unknown): Partial<IdleCompactionPreferences>;
