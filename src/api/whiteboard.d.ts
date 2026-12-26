/**
 * The whiteboard: one surface a person and a model plan on together.
 *
 * A structured scene rather than a bitmap, and that is the whole design. If a board were pixels,
 * the model could only look at it — the vision path can read a diagram, roughly, and say what it
 * sees. As objects with ids and positions it can be *read exactly*, so "the note you labelled
 * auth flow" is a reference rather than a guess, and the model contributes by adding objects that
 * are then as draggable as anything a person put there. That difference is what makes it a room
 * both parties are in rather than a picture one of them posts at the other.
 *
 * It also means a board can become something. A planning surface whose contents are typed can be
 * turned into a task list, a brief, an ADR. A screenshot cannot.
 *
 * Flat list, parent ids for grouping. Dragging is editing x and y. The simplicity is not an
 * accident: every tool of this shape converges on it because anything richer has to be
 * maintained through every move, resize and undo.
 */
/** What a board object is. Ink, images and groups are the second wave; the model carries them now
 *  so a board written today still parses once they arrive. */
export type BoardObjectKind = 'note' | 'text' | 'ink' | 'image' | 'comment' | 'group';
export declare const BOARD_OBJECT_KINDS: readonly BoardObjectKind[];
/**
 * Who put it there.
 *
 * Not decoration. On a shared surface this is how a person tells their own note from a
 * suggestion at a glance, and it is what makes "clear everything the model added" one action
 * instead of an archaeology exercise. It is also provenance: the same instinct as the carbon.
 */
export type BoardAuthorKind = 'person' | 'model' | 'agent';
export interface BoardAuthor {
    kind: BoardAuthorKind;
    /** The model or agent name, when it was not a person. */
    name?: string;
}
export interface BoardObject {
    id: string;
    kind: BoardObjectKind;
    x: number;
    y: number;
    width?: number;
    height?: number;
    /** note, text and comment. */
    text?: string;
    /** ink: a flat [x, y, x, y, …] path, relative to the object's own origin. */
    points?: number[];
    /** image: the content-addressed asset id. */
    asset?: string;
    /** comment: the object it is attached to, so it travels with what it is about. */
    anchor?: string;
    /** group membership. */
    parent?: string;
    color?: string;
    author: BoardAuthor;
    /** ISO creation time. */
    at: string;
    /** The turn that added it, joining a board back to the carbon that explains it. */
    turn?: string;
}
export interface Board {
    version: 1;
    threadId: string;
    objects: BoardObject[];
    updatedAt: string;
}
/** A board is a persisted document read back from disk, so everything about it is bounded. */
export declare const BOARD_OBJECT_LIMIT = 5000;
export declare const BOARD_TEXT_LIMIT = 10000;
export declare const BOARD_POINT_LIMIT = 20000;
export declare const BOARD_ID_LIMIT = 128;
/** Far enough for any plausible surface; past it a coordinate is a bug, not a position. */
export declare const BOARD_COORDINATE_LIMIT = 1000000;
export declare const emptyBoard: (threadId: string) => Board;
/**
 * Normalize one object, or reject it.
 *
 * Rejection is per object rather than per board: a single malformed entry — a torn write, a tool
 * that sent a bad coordinate — costs that object, not the afternoon's planning around it.
 */
export declare function normalizeBoardObject(value: unknown): BoardObject | null;
export declare function normalizeBoard(value: unknown, threadId: string): Board;
/**
 * What an update may change. Author and creation time are absent by construction, not by check:
 * the one thing a shared board is relied on to answer is who put this here.
 */
export type BoardUpdatePatch = Partial<Omit<BoardObject, 'id' | 'kind' | 'author' | 'at'>>;
/** The edits a person or a tool can make. Deliberately small: add, change, move, remove. */
export type BoardEdit = {
    op: 'add';
    object: unknown;
} | {
    op: 'update';
    id: string;
    patch: BoardUpdatePatch;
} | {
    op: 'remove';
    id: string;
};
/**
 * Apply edits, returning a new board.
 *
 * Author and creation time are not patchable. Letting an update rewrite them would make the one
 * thing the board is relied on to answer — who put this here — editable by whoever came second.
 */
export declare function applyBoardEdits(board: Board, edits: readonly BoardEdit[]): Board;
/**
 * The board as text, which is how a model reads it without vision.
 *
 * Positions are included because layout carries meaning on a planning surface — two notes side
 * by side are related, and a model that cannot see that is guessing. Rounded, because nobody
 * needs a note's position to the pixel and the precision would just cost context on every turn.
 */
export declare function describeBoard(board: Board): string;
