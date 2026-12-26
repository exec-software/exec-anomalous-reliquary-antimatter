/** Renderer transport: mono, signed 16-bit little-endian PCM. */
export interface SpeechPcmChunk {
    audioBase64: string;
    sampleRate: number;
    channels: 1;
    format: 'pcm16le';
}
export declare class SpeechDecodeError extends Error {
}
export declare const MAX_STREAM_SPEECH_BYTES: number;
/** Incremental WAV/PCM parser. Only incomplete frames or bounded headers survive each push. */
export declare class SpeechStreamDecoder {
    private pending;
    private tail;
    private shape?;
    private state;
    private remaining;
    private padding;
    private declaredBytes?;
    private received;
    private headerBytes;
    private dataSeen;
    private done;
    private frameCount;
    constructor(headers: Headers);
    push(input: Uint8Array): SpeechPcmChunk[];
    finish(): {
        sampleRate: number;
        channels: 1;
        frames: number;
    };
    private consume;
    private parse;
    private pcm;
}
