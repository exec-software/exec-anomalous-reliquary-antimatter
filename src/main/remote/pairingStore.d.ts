import type { PairingExchangeInput, RemoteAccessMode, RemoteCapability } from './protocol';
export interface SecretProtector {
    seal(plaintext: string): string;
    open(ciphertext: string): string;
}
export interface PublicHostIdentity {
    id: string;
    name: string;
    createdAt: number;
}
export interface PublicDeviceRecord {
    id: string;
    name: string;
    clientVersion: string;
    capabilities: RemoteCapability[];
    maxAccess: RemoteAccessMode;
    createdAt: number;
    lastSeenAt: number | null;
    revokedAt: number | null;
}
export interface PairingOffer {
    id: string;
    /** One-time material for the in-app scanner or explicit paste exchange. Never log or persist it. */
    secret: string;
    hostId: string;
    expiresAt: number;
    capabilities: RemoteCapability[];
    maxAccess: RemoteAccessMode;
}
export interface PairingResult {
    host: PublicHostIdentity;
    device: PublicDeviceRecord;
    /** Returned once. The host persists only a keyed hash. */
    credential: string;
}
export interface PairingStoreOptions {
    path: string;
    hostName: string;
    protector: SecretProtector;
    now?: () => number;
    randomBytes?: (size: number) => Buffer;
    offerTtlMs?: number;
    maxOffers?: number;
    maxDevices?: number;
    touchIntervalMs?: number;
    /** Fault-injection seam. The default is the private atomic-file writer. */
    writeFile?: (path: string, contents: string) => void;
}
export declare class PairingStore {
    private readonly path;
    private readonly protector;
    private readonly now;
    private readonly randomBytes;
    private readonly offerTtlMs;
    private readonly maxOffers;
    private readonly maxDevices;
    private readonly touchIntervalMs;
    private readonly writeFile;
    private readonly offers;
    private readonly offerConsumedListeners;
    private readonly revokeListeners;
    private state;
    private hostSecret;
    constructor(options: PairingStoreOptions);
    identity(): PublicHostIdentity;
    listDevices(includeRevoked?: boolean): PublicDeviceRecord[];
    activeDevice(deviceId: string): PublicDeviceRecord | null;
    createOffer(options: {
        capabilities: readonly RemoteCapability[];
        maxAccess: RemoteAccessMode;
        ttlMs?: number;
    }): PairingOffer;
    /** In-memory pairing material must not survive a listener restart or disable. */
    clearOffers(): number;
    /** Invalidates one UI-owned offer without disturbing any future replacement offer. */
    cancelOffer(offerId: string): boolean;
    exchangeOffer(input: PairingExchangeInput & {
        secret: string;
    }): PairingResult;
    authenticate(credential: string): PublicDeviceRecord | null;
    revoke(deviceId: string): boolean;
    onRevoked(listener: (deviceId: string) => void): () => void;
    onOfferConsumed(listener: (offerId: string) => void): () => void;
    private load;
    private persist;
    private commit;
    private entropy;
    private token;
    private hash;
    private dropExpiredOffers;
}
