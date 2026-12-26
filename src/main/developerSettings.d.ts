import { type AutoContinueSettings } from './autoContinue';
import { type GuardrailSettings } from './guardrails';
import { type ImpulseSettings } from '../api/impulse';
/**
 * Developer settings: the switches that change how a turn is run.
 *
 * Kept apart from Settings, and from a model profile, because that is what they are. A profile
 * describes a model — its window, its output ceiling, its brief. These describe Antimatter's own
 * behaviour around whatever model is answering, they are the sort of thing you turn on to get
 * through an evening's work with a smaller model, and they are the sort of thing that should be
 * easy to find and turn off again when it turns out to have been a bad idea.
 *
 * In the main process rather than the renderer, for the same reason the model choice is: this is
 * one setting per install, and it has to be readable before any window exists, because an agent
 * or a scheduled run is a turn too.
 */
/**
 * Whether a screen capture is put to the person every time.
 *
 * Every capture asks, because a display holds whatever is on it — the mail client, the password
 * manager — and that is worth an interruption. The one exception is automatic, and on some sessions
 * it cannot be reached at all: recognising one of Antimatter's own windows needs the capturer to
 * name windows, and a Wayland/PipeWire session publishes no titles — it offers one nameless window
 * and one screen. There the only capture that works is the whole display, which always asks, so a
 * model checking what it just drew asks on every look, and a GUI built over twenty iterations is
 * twenty dialogs.
 *
 * This is the person answering that question once, in advance. It applies to `screenshot` under
 * Full access and to nothing else: Ask first still asks, Read only still refuses, and a command
 * that installs packages stays a separate question — one nobody can answer before seeing it.
 */
export interface ScreenCaptureSettings {
    withoutAsking: boolean;
}
/**
 * Whether a command that reaches past the project is put to the person every time.
 *
 * Full access is permission over the project; a command line is the one tool argument that can
 * step outside it — `sudo`, the system package managers, a `pip --user` or
 * `--break-system-packages` install that lands in front of every Python program on the machine.
 * Those are put to the person by default, and the default is not paranoia: a model asked for a
 * GIMP clone once installed Pillow 12.3 machine-wide to get around a missing ImageTk.
 *
 * This is the person answering that question once, in advance, for a machine that is theirs to
 * change — a development box where `sudo` is wired to a Vault credential and every install is
 * expected. It applies to the command tools under Full access and to nothing else: Ask first
 * still asks, Read only still refuses, a screen capture is still the camera's own question, and
 * sending an image to a non-loopback vision source still asks per call, because that one is not
 * a change to this machine but a copy leaving it.
 */
export interface MachineWideSettings {
    withoutAsking: boolean;
}
/**
 * Whether Chromium may use the GPU.
 *
 * Antimatter called `app.disableHardwareAcceleration()` unconditionally, commented only "for
 * performance". On a machine whose GPU is also the inference device that is a defensible trade —
 * compositing a desktop competes with a model for the same memory bus — but it is the wrong
 * default for everyone, and it is invisible: the one thing it certainly costs is WebGL, which
 * simply does not run. A page built with it renders blank in the preview pane with no error, and
 * the only way to see your own work is to leave for a real browser.
 *
 * Chromium's switch is process-wide. There is no per-view form of it, so a preview pane that can
 * run WebGL means an application that uses the GPU, and this is the one knob for both.
 *
 * Read before the first window exists, because `disableHardwareAcceleration` has to be called
 * before the app is ready — which is also why changing it takes a restart.
 */
export interface HardwareAccelerationSettings {
    enabled: boolean;
}
/**
 * On. The preview pane is where a person looks at what they just built, and a pane that cannot
 * run WebGL cannot show them. Turn it off on a box where the GPU belongs to inference alone and
 * the desktop should not touch it.
 */
export declare const DEFAULT_HARDWARE_ACCELERATION: HardwareAccelerationSettings;
export declare function normalizeHardwareAcceleration(value: unknown): HardwareAccelerationSettings;
/**
 * Experimental: keep a local, versioned copy of every file a tool is about to change.
 *
 * A carbon says why a turn did something and deliberately does not keep the data. This keeps the
 * data, so "I realised an hour later that we were wrong" has an answer that is not `git reset`.
 * Off by default and experimental because it writes to the workspace and because its guarantee is
 * deliberately rigid: with it on, a write whose prior state cannot be captured fails rather than
 * proceeding unprotected.
 *
 * It covers `write_file` and `edit_file`, which are the only tools that change a file through
 * Antimatter. It does NOT cover `run_command`, so a shell that deletes a tree still does.
 */
export interface FileHistorySettings {
    enabled: boolean;
}
/** Off. It is experimental, it writes to the project directory, and it changes how a write fails. */
export declare const DEFAULT_FILE_HISTORY: FileHistorySettings;
export declare function normalizeFileHistory(value: unknown): FileHistorySettings;
/**
 * Experimental: a whiteboard per conversation, for planning with the model on one surface.
 *
 * Off by default because it is unfinished rather than because it is dangerous. It adds a page,
 * a per-chat document under `~/.antimatter/boards`, and tools a model can use to put objects on
 * a board. Nothing is created until it is switched on.
 */
export interface WhiteboardSettings {
    enabled: boolean;
}
export declare const DEFAULT_WHITEBOARD: WhiteboardSettings;
export declare function normalizeWhiteboard(value: unknown): WhiteboardSettings;
export interface CodeGraphSettings {
    enabled: boolean;
}
export interface LambdaSettings {
    enabled: boolean;
}
export interface DeveloperSettings {
    autoContinue: AutoContinueSettings;
    /** The tool-loop stop conditions; see guardrails.ts for why they are switchable at all. */
    guardrails: GuardrailSettings;
    screenCapture: ScreenCaptureSettings;
    machineWide: MachineWideSettings;
    hardwareAcceleration: HardwareAccelerationSettings;
    fileHistory: FileHistorySettings;
    whiteboard: WhiteboardSettings;
    codeGraph: CodeGraphSettings;
    lambda: LambdaSettings;
    /**
     * Experimental: a heartbeat that lets a model begin a turn itself.
     *
     * `enabled` only starts the heartbeat. It cannot queue work or say anything to anyone until
     * `mayAct` and `maySpeak` are turned on separately, because those are three different decisions
     * and only the first one is cheap to undo. See `src/api/impulse.ts`.
     */
    impulse: ImpulseSettings;
}
/**
 * On, unlike the other switches here.
 *
 * This one does not grant a capability, it removes a prompt in front of one the model already
 * has. Asked every time, a model checking the page it just wrote has to interrupt the person to
 * do it — so it stops checking, and reports work as finished that it never looked at. A wrong
 * answer delivered confidently costs more than an unprompted capture of a screen the person is
 * sitting in front of. Turn it off in Settings when that trade does not hold.
 */
export declare const DEFAULT_SCREEN_CAPTURE: ScreenCaptureSettings;
export declare function normalizeScreenCapture(value: unknown): ScreenCaptureSettings;
/**
 * Off, unlike screen capture.
 *
 * The capture switch removes a prompt in front of something that reads; this one removes a prompt
 * in front of something that writes, outside the project, where no later edit undoes it. A fresh
 * install should ask. Someone who wants it on knows why.
 */
export declare const DEFAULT_MACHINE_WIDE: MachineWideSettings;
export declare function normalizeMachineWide(value: unknown): MachineWideSettings;
export declare const DEFAULT_DEVELOPER_SETTINGS: DeveloperSettings;
export declare const useConfigPath: (path: string) => void;
export declare function normalize(value: unknown): DeveloperSettings;
export declare function read(): DeveloperSettings;
export declare function save(next: unknown): DeveloperSettings;
