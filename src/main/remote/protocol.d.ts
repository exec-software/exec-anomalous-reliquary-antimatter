export declare const REMOTE_PROTOCOL_MAJOR: 1;
export declare const REMOTE_LIMITS: {
    readonly jsonBodyBytes: number;
    readonly jsonResponseBytes: number;
    readonly eventResponseBytes: number;
    readonly idCharacters: 128;
    readonly deviceNameCharacters: 80;
    readonly modelIdCharacters: 512;
    readonly messageCharacters: number;
    readonly steerCharacters: number;
    readonly titleCharacters: 240;
    readonly attachmentCount: 32;
    readonly canonicalDepth: 32;
};
export type RemoteCapability = 'chat' | 'files' | 'previews' | 'terminal' | 'orchestrator' | 'approvals';
export type RemoteAccessMode = 'read' | 'ask' | 'full';
export interface RemoteModelKey {
    providerId: string;
    modelId: string;
}
export interface PairingExchangeInput {
    offerId: string;
    deviceName: string;
    clientVersion: string;
    protocol: {
        major: typeof REMOTE_PROTOCOL_MAJOR;
        minor: number;
    };
    requestedCapabilities: RemoteCapability[];
}
interface CommandBase {
    protocolVersion: typeof REMOTE_PROTOCOL_MAJOR;
    workspaceId: string;
    projectId: string;
    commandId: string;
    expectedThreadRevision?: string;
}
export interface StartTurnCommand extends CommandBase {
    kind: 'turn.start';
    expectedThreadRevision: string;
    payload: {
        threadId: string;
        requestId: string;
        userMessageId: string;
        responseMessageId: string;
        model: RemoteModelKey;
        content: string;
        attachmentIds: string[];
        accessMode: RemoteAccessMode;
    };
}
export interface CancelTurnCommand extends CommandBase {
    kind: 'turn.cancel';
    payload: {
        requestId: string;
    };
}
export interface SteerTurnCommand extends CommandBase {
    kind: 'turn.steer';
    payload: {
        requestId: string;
        note: string;
        now: boolean;
    };
}
export interface ResolveApprovalCommand extends CommandBase {
    kind: 'approval.resolve';
    payload: {
        requestId: string;
        approvalId: string;
        approved: boolean;
    };
}
export interface CreateThreadCommand extends CommandBase {
    kind: 'thread.create';
    payload: {
        clientThreadId: string;
        title: string;
        model?: RemoteModelKey;
    };
}
export interface RenameThreadCommand extends CommandBase {
    kind: 'thread.rename';
    payload: {
        threadId: string;
        title: string;
    };
}
export interface PinThreadCommand extends CommandBase {
    kind: 'thread.set_pinned';
    payload: {
        threadId: string;
        pinned: boolean;
    };
}
export interface SetThreadModelCommand extends CommandBase {
    kind: 'thread.set_model';
    payload: {
        threadId: string;
        model: RemoteModelKey;
    };
}
export interface DeleteThreadCommand extends CommandBase {
    kind: 'thread.delete';
    payload: {
        threadId: string;
    };
}
export type RemoteCommand = StartTurnCommand | CancelTurnCommand | SteerTurnCommand | ResolveApprovalCommand | CreateThreadCommand | RenameThreadCommand | PinThreadCommand | SetThreadModelCommand | DeleteThreadCommand;
export interface RemoteCommandReceipt {
    commandId: string;
    requestId: string | null;
    disposition: 'accepted' | 'already_finished';
    acceptedAt: number;
    result?: {
        threadId: string;
        clientThreadId: string;
    };
}
export interface EventCursor {
    epoch: string;
    sequence: number;
}
export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | {
    [key: string]: JsonValue;
};
export declare class RemoteProtocolError extends Error {
    readonly code: string;
    readonly status: number;
    readonly retryable: boolean;
    constructor(code: string, message: string, status?: number, retryable?: boolean);
}
export declare const parseOpaqueId: (value: unknown, label?: string) => string;
export declare function parsePairingExchange(value: unknown): PairingExchangeInput;
export declare const commandRequestId: (command: RemoteCommand) => string | null;
export declare function parseRemoteCommand(value: unknown): RemoteCommand;
export declare function parseEventCursor(epoch: unknown, sequence: unknown): EventCursor | null;
export declare function canonicalJson(value: unknown): string;
export declare function canonicalPayloadHash(value: unknown): string;
export declare function assertBodySize(value: unknown): void;
export declare function assertResponseSize(value: unknown): void;
export declare function accessRank(mode: RemoteAccessMode): number;
export {};
