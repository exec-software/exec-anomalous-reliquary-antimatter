export declare const PRIVATE_DIRECTORY_MODE = 448;
export declare const PRIVATE_FILE_MODE = 384;
export declare const migratePrivateDirectory: (path: string) => boolean;
export declare const migratePrivateFile: (path: string) => boolean;
/** Create an owned state directory and make an existing one private before writing into it. */
export declare function ensurePrivateDirectory(path: string): void;
/**
 * Whether this process is a test run, and whether it was given a home of its own.
 *
 * `npm test` points HOME at a temporary directory for every test child, so a store writing to
 * `~/.antimatter` there is writing inside the sandbox and is perfectly safe. A test run started
 * another way — `npx tsx --test test/foo.test.ts`, an editor's runner — inherits the real HOME,
 * and then every default store path is live user data.
 */
export declare function detectTestRun(environment: Record<string, string | undefined>, argv: readonly string[], execArgv: readonly string[]): {
    underTest: boolean;
    sandboxedHome: boolean;
};
/**
 * Refuse to write live application state from a test.
 *
 * Every private store funnels through the write below, which makes this the one place that can
 * say no on behalf of all of them. It exists because the alternative was demonstrated: the
 * conversation store's path is module state that tests redirect and restore, a write that outlived
 * its redirect landed after teardown, and 18 MiB of somebody's real conversations were replaced
 * with `{"title":"Concurrent start"}`. The bug was the late write; the reason it was expensive is
 * that the default path for a test is the user's own data.
 *
 * Deliberately not a warning. A test that reaches live state has already lost the thing that
 * makes it a test, and the only useful outcome is a loud failure naming the path.
 *
 * The decision is a pure function so it can be tested from inside a sandboxed run, where the
 * refusal itself can never fire.
 */
export declare function livesInUserState(path: string, context: {
    underTest: boolean;
    sandboxedHome: boolean;
    home: string;
}): boolean;
/**
 * Replace one private file atomically. A unique, exclusive temporary file prevents a stale temp
 * path or symlink from redirecting a write, and its 0600 mode follows the inode through rename.
 *
 * Bytes are accepted as well as text, for the one piece of private state that is not JSON: the
 * copy of a chosen notification sound. `encoding` applies to a string and is ignored for a
 * buffer, so both take exactly the same path.
 */
export declare function writePrivateFileAtomic(path: string, contents: string | Uint8Array): void;
