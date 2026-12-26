import type { SecretProtector } from './pairingStore';
export interface SafeStorageAdapter {
    isEncryptionAvailable(): boolean;
    getSelectedStorageBackend?(): string;
    encryptString(value: string): Buffer;
    decryptString(value: Buffer): string;
}
/**
 * Electron's Linux `basic_text` backend still makes isEncryptionAvailable() return true, but its
 * ciphertext is protected only by a hard-coded key. Remote device and TLS secrets therefore require
 * one of Electron's OS-keyring backends. macOS and Windows retain Electron's normal availability gate.
 */
export declare function secureRemoteStorageAvailable(storage: SafeStorageAdapter, platform?: NodeJS.Platform): boolean;
export declare function createRemoteSafeStorageProtector(storage: SafeStorageAdapter, platform?: NodeJS.Platform): SecretProtector & {
    available(): boolean;
};
