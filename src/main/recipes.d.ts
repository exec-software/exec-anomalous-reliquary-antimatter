/**
 * Recipes: models that need more than this box, and bringing the rest of it up.
 *
 * A model that does not fit on one machine is not a different kind of model — it is the same
 * request with a precondition. MiMo's weights are 155 GiB against ~96 of local VRAM, so its
 * llama-server is started with `--rpc <peer>` and the layers are split. When that peer is not
 * listening the load fails several minutes in, and what reaches the person is HTTP 500 from the
 * local server: nothing in it says which of two machines was the problem, or that a machine was
 * involved at all.
 *
 * A recipe is the missing half of that: the models it applies to, and the peers they need. Before
 * a turn goes out on one of those models, each peer is probed, and one that is down is started if
 * the recipe says how.
 *
 * Nothing about any particular network lives in this file. Hosts, ports, unit names and the
 * command that starts a peer are read from the user's own configuration, for the same reason the
 * orchestration profiles beside them are: a topology is a fact about someone's machines, not
 * about Antimatter, and it has no business in a published repository. A checkout with no recipes
 * behaves exactly as it did before.
 *
 * `~/.antimatter/recipes/*.yaml`, one per recipe:
 *
 *     id: two-box
 *     name: MiMo across both boxes
 *     models: [mimo-v26-flash]
 *     peers:
 *       - name: the second box
 *         host: 192.0.2.10
 *         port: 50052
 *         start: ssh -o BatchMode=yes {host} systemctl --user start beholdd-rpc.service
 */
export interface RecipePeer {
    /** What this machine is called when Antimatter has to talk about it. */
    name: string;
    host: string;
    port: number;
    /**
     * What to run when the peer is not answering, or null to only report it.
     *
     * Comes from the configuration file and nowhere else — never from a model, a tool call or a
     * conversation. `{host}` and `{port}` are substituted; nothing else is interpolated, so the
     * command a person wrote is the command that runs.
     */
    start: string | null;
    /** How long to wait for the port after starting it. */
    startTimeoutMs: number;
}
export interface Recipe {
    id: string;
    name: string;
    /** Model ids this recipe applies to, compared case-insensitively. */
    models: string[];
    peers: RecipePeer[];
    path: string;
}
export declare const useRoot: (path: string) => void;
export declare const location: () => string;
export declare function list(): Recipe[];
/** The recipe covering a model id, or null when the model needs only this machine. */
export declare function forModel(modelId: string, recipes?: Recipe[]): Recipe | null;
/**
 * Whether this machine is already talking to the peer.
 *
 * Asked before the probe below, because probing the shard this exists to manage does not just
 * give the wrong answer — it causes the wrong answer, permanently.
 *
 * `ggml-rpc-server` listens with a backlog of one. It accepts a single client into the program,
 * and the kernel will hold exactly one more connection pending behind it. A probe that connects
 * and hangs up does not give that slot back: an accepted-by-the-kernel connection stays in the
 * queue until the program takes it, and the program cannot, because it is inside its serve loop
 * for llama-server. From the second probe onwards every SYN to that port is dropped without a
 * reply — which is why probing a working shard times out rather than being refused.
 *
 * So the old code poisoned the port it was checking, once per turn, and then read its own damage
 * as the peer being down: it tried to start a machine that was already running, and told the
 * person the model would fail to load while the model was loaded and answering. Reproduced here
 * against a local shard — one abandoned probe, and every later connection timed out. (It clears
 * when the real client disconnects and the program drains the queue, so a restart is the cure.)
 *
 * An established socket from this box to that endpoint settles it without touching the port. It
 * is better evidence than a fresh connection could be: not merely that something is listening,
 * but that the thing we need it for is already happening.
 *
 * Linux only, by reading the kernel's socket tables — there is no portable way to ask this, and
 * nowhere else runs the RPC split. Anything unexpected reads as false, which is the old
 * behaviour: probe, and start it if the probe says nothing is there.
 */
export declare function peerInUse(host: string, port: number): Promise<boolean>;
/** Whether something is listening, which is all that can be asked of an RPC shard over TCP. */
export declare function peerAnswers(host: string, port: number, timeoutMs?: number): Promise<boolean>;
export interface PeerOutcome {
    peer: RecipePeer;
    /** True when the peer is listening now, whether it already was or was started. */
    ready: boolean;
    /** What happened, in a form that can be shown to a person. */
    detail: string;
    /** True when this call started it, so a turn can say why it waited. */
    started: boolean;
}
export interface EnsureOptions {
    /** Told about each step, so a waiting turn can say what it is waiting for. */
    onProgress?: (message: string) => void;
    probe?: (host: string, port: number) => Promise<boolean>;
    /** Asked before `probe`; see peerInUse for why a busy shard cannot answer one. */
    inUse?: (host: string, port: number) => Promise<boolean>;
    run?: (command: string, peer: RecipePeer) => Promise<void>;
    now?: () => number;
    sleep?: (ms: number) => Promise<void>;
}
/**
 * Brings every peer a recipe names up, and reports on each.
 *
 * Never throws for a peer that will not start: the caller decides whether a turn can go ahead
 * without it. Some models will still answer from one box, more slowly, and refusing the turn
 * outright would be a worse outcome than a slow one.
 */
export declare function ensurePeers(recipe: Recipe, options?: EnsureOptions): Promise<PeerOutcome[]>;
/** One line for the carbon and the turn, or null when every peer was already up. */
export declare function summarize(recipe: Recipe, outcomes: PeerOutcome[]): string | null;
