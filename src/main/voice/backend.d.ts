import type { ProviderConfig } from '../../api/types';
import { type SpeechPcmChunk } from './speechStream';
export type VoiceInputMode = 'chat-audio' | 'transcriptions';
export interface VoiceBackendOptions {
    signal?: AbortSignal;
    timeoutMs?: number;
    /** Explicit consent for sending audio/text to a configured non-loopback HTTPS source. */
    allowRemote?: boolean;
}
export interface VoiceInputOptions extends VoiceBackendOptions {
    mode: VoiceInputMode;
}
export interface VoiceBackendCapabilities {
    modelAvailable: boolean;
    input: 'supported' | 'unsupported' | 'unknown';
    /** Route presence only, not proof the selected model has successfully generated speech. */
    speech: 'available' | 'unsupported' | 'unknown';
    realtime: boolean;
    notes: string[];
}
export declare const MAX_VOICE_AUDIO_BYTES: number;
export declare const MAX_VOICE_AUDIO_SECONDS = 120;
export declare const MAX_VOICE_SPEECH_TEXT = 4000;
export declare class VoiceBackendError extends Error {
    readonly code: 'configuration' | 'audio' | 'http' | 'response' | 'cancelled' | 'timeout' | 'network';
    constructor(code: 'configuration' | 'audio' | 'http' | 'response' | 'cancelled' | 'timeout' | 'network', message: string);
}
export declare function isLocalVoiceSource(source: Pick<ProviderConfig, 'baseUrl'>): boolean;
/** Validate the PCM recorder contract before any network transfer. No filenames or URLs accepted. */
export declare function validateVoiceWav(audio: Uint8Array): void;
export declare function transcribeVoice(source: ProviderConfig, model: string, wav: Uint8Array, options: VoiceInputOptions): Promise<{
    text: string;
    model: string;
}>;
export declare function synthesizeVoice(source: ProviderConfig, model: string, voice: string, text: string, options?: VoiceBackendOptions): Promise<{
    audio: Uint8Array;
    mediaType: 'audio/wav';
    model: string;
}>;
/** Emit playable PCM before synthesis finishes; never accumulate the complete speech response. */
export declare function synthesizeVoiceStream(source: ProviderConfig, model: string, voice: string, text: string, onChunk: (chunk: SpeechPcmChunk) => void | Promise<void>, options?: VoiceBackendOptions): Promise<{
    model: string;
    sampleRate: number;
    channels: number;
    frames: number;
}>;
/** Read-only discovery never sends audio, invokes a completion, or loads a model. */
export declare function probeVoiceBackend(source: ProviderConfig, model: string, options: VoiceBackendOptions & {
    inputMode: VoiceInputMode | 'realtime';
}): Promise<VoiceBackendCapabilities>;
/** Optional installed Kokoro preset. It remains ephemeral and separate from chat source catalogs. */
export declare function discoverLocalSpeechSource(signal?: AbortSignal): Promise<ProviderConfig | null>;
