/** Main-process turn ownership mirrored into the desktop, without device credentials. */
export interface RemoteDesktopTurn {
    threadId: string;
    runId: string;
    responseMessageId: string;
    providerId: string;
    modelId: string;
    sourceName: string;
    startedAt: number;
  steering?: { id: string; state: 'queued' | 'delivered' | 'discarded' };
}
export type RemoteDesktopTurnIdentity = Pick<RemoteDesktopTurn, 'threadId' | 'responseMessageId'>;
export type RemoteDesktopSteeringIdentity = RemoteDesktopTurnIdentity & { noteId: string };
export interface RemoteDesktopTurnsSnapshot {
    revision: number;
    turns: RemoteDesktopTurn[];
    finished?: {
        runId: string;
        failed: boolean;
        finishedAt: number;
        steering?: RemoteDesktopTurn['steering'];
    };
}
