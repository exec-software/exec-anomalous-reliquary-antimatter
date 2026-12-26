import type { NyBuildResult, NyDiagnostic, NyProjectResult } from '../../api/ny';
import { type NyToolchainOptions } from './ny';
export declare function nySourcePath(root: string, path: string): string;
export declare function parseNyDiagnostics(output: string, root: string, source: string, fallback?: boolean): NyDiagnostic[];
/** Compile only: checking never executes the user's program. All arguments remain an argv. */
export declare function buildNyFile(root: string, path: string, mode: 'check' | 'build', options?: NyToolchainOptions, signal?: AbortSignal): Promise<NyBuildResult>;
/** A deliberately ordinary source project; Ny v1 does not ship a package-manager CLI. */
export declare function createNyProject(parent: string, name: string): NyProjectResult;
