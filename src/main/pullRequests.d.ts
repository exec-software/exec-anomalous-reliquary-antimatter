export interface PullRequestRepository {
    workspace: string;
    owner: string;
    name: string;
    slug: string;
    url: string;
}
export interface PullRequestSummary {
    number: number;
    title: string;
    url: string;
    author: string;
    draft: boolean;
    base: string;
    head: string;
    updatedAt: string;
    review: 'approved' | 'changes-requested' | 'required' | 'none';
    checks: 'passing' | 'failing' | 'pending' | 'none';
}
export interface PullRequestIssue {
    kind: 'no-workspace' | 'git-missing' | 'not-repository' | 'no-origin' | 'unsupported-origin' | 'gh-missing' | 'authentication' | 'unreachable' | 'failed';
    message: string;
    action: string;
}
export interface PullRequestListState {
    repository: PullRequestRepository | null;
    items: PullRequestSummary[];
    limit: number;
    fetchedAt: number;
    issue: PullRequestIssue | null;
}
export interface PullRequestDetail {
    repository: PullRequestRepository;
    pullRequest: PullRequestSummary;
    body: string;
    files: Array<{
        path: string;
        additions: number;
        deletions: number;
    }>;
    changedFiles: number;
    additions: number;
    deletions: number;
    filesTruncated: boolean;
}
export type PullRequestCommand = (command: 'git' | 'gh', args: readonly string[], cwd: string) => Promise<string>;
/** No shell, checkout, hooks, prompts, token storage, or write-capable GitHub commands. */
export declare const runPullRequestCommand: PullRequestCommand;
/** Parse only a GitHub.com repository identity; never reuse a remote's credentials as a URL. */
export declare function githubRepository(remote: string, workspace: string): PullRequestRepository | null;
export declare function pullRequestChecks(value: unknown): PullRequestSummary['checks'];
export declare function listPullRequests(workspace: string | null, run?: PullRequestCommand): Promise<PullRequestListState>;
export declare function readPullRequest(workspace: string | null, number: number, run?: PullRequestCommand): Promise<PullRequestDetail>;
/** Bounded, authenticated read for review chats; never shells out to an arbitrary gh command. */
export declare function readPullRequestPatch(workspace: string | null, number: number, offset?: number, run?: PullRequestCommand): Promise<{
    repository: string;
    number: number;
    totalLines: number;
    offset: number;
    nextOffset: number | null;
    patch: string;
}>;
