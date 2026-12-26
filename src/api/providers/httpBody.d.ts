/** Limits hostile or broken HTTP peers without constraining streamed generation. */
export declare const MAX_PROVIDER_ERROR_BYTES: number;
export declare const MAX_PROVIDER_JSON_BYTES: number;
export declare function redactProviderSecrets(text: string, ...secrets: Array<string | undefined>): string;
/** A diagnostic destination without URL credentials, query tokens, or fragments. */
export declare function publicProviderEndpoint(value: string): string;
export declare function boundedResponseText(response: Response, limit: number): Promise<string>;
export declare function boundedResponseJson(response: Response, limit?: number): Promise<unknown>;
