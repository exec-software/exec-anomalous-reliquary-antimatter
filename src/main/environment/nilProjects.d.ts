import type { NyBuildResult, NyProjectResult } from '../../api/ny';
import type { NilProjectDescription, NilProjectLanguage, NilProjectTarget } from '../../api/nilProject';
import { type NyToolchain, type NyToolchainOptions } from './ny';
export type { NilProjectDescription, NilProjectLanguage, NilProjectTarget } from '../../api/nilProject';
export interface NilProjectInvocation {
    command: string;
    args: string[];
    cwd: string;
    label: string;
}
/**
 * Manifest names in the driver's own precedence order.
 *
 * NILData is the current (v2) project format and what `nilbuild init` and `nilbuild convert`
 * write; JSON and YAML stay readable for projects created before that move. `nilbuild --help`
 * states the search as "nearest nil.project.nildata, .json, .yaml or .yml", and the driver owns
 * parsing — Antimatter only has to find the file and hand it over with --project.
 *
 * Looking for the JSON name alone made every current-format project invisible to the app: no
 * project actions, no Pensieve compiler feedback (`probe` returns null and the automatic check
 * goes quiet without reporting anything), and no application boundary for project notes in
 * `projectRoot`. Discovery accepts all four; only the starter below still writes JSON.
 */
export declare const NIL_MANIFEST_NAMES: readonly ["nil.project.nildata", "nil.project.json", "nil.project.yaml", "nil.project.yml"];
/** The nearest manifest wins; never inherit configuration from outside the open workspace. */
export declare function findNilProject(root: string, sourcePath?: string): string | null;
/** nilbuild owns manifest parsing and policy, including duplicate keys and unknown fields. */
export declare function describeNilProject(root: string, sourcePath?: string, options?: NyToolchainOptions, signal?: AbortSignal): Promise<NilProjectDescription | null>;
/** Use only the driver's published argv; never pass a program argument through a shell. */
export declare function nilProjectInvocation(project: NilProjectDescription, tools: NyToolchain, action: 'check' | 'build' | 'run', target?: NilProjectTarget, programArgs?: string[]): NilProjectInvocation;
export declare function nilProjectCompileArgs(project: NilProjectDescription, output: string, tools: NyToolchain, options?: {
    debugInfo?: boolean;
}): string[];
/** Check/build never execute the program. nilbuild checks first and publishes an artifact only on success. */
export declare function buildNilProject(root: string, sourcePath: string | undefined, mode: 'check' | 'build', options?: NyToolchainOptions, signal?: AbortSignal, target?: NilProjectTarget): Promise<NyBuildResult>;
/** Ordinary, inspectable project files matching the installed driver's nil.project.v1 contract. */
export declare function createNilProject(parent: string, name: string, language?: NilProjectLanguage): NyProjectResult;
