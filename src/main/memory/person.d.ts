/**
 * Who Antimatter is talking to.
 *
 * A model with no idea who it is working for addresses nobody. It cannot greet the person, cannot
 * refer to them in a note it writes about them, and asks again next week what it was told on
 * Monday. This is the smallest thing that fixes it: a name, how to refer to them, and whatever
 * they want to say about themselves.
 *
 * It is deliberately not the same as the notes beside it. Notes are what the model works out as
 * it goes; this is an identity card, filled in on the Settings page in the person's own words —
 * except the name and pronouns, which the model may fill in when it is told them, because being
 * told your name and writing it down is the ordinary way of learning it.
 *
 * Kept in ~/.antimatter/user.json with the rest of the runtime state, readable and private
 * (0600): it is personal, and it is one short file a person can open, edit or delete.
 */
export interface Person {
    /** What Antimatter calls them. Empty until somebody says. */
    name: string;
    /** How to refer to them in the third person. Empty means they/them rather than a guess. */
    pronouns: string;
    /** Their own words about themselves. Written on the Settings page; the model never edits it. */
    about: string;
    /** When any of it last changed, in ms since the epoch; 0 while nothing has been set. */
    updatedAt: number;
}
export declare const EMPTY: Person;
export declare const MAX_NAME = 60;
export declare const MAX_PRONOUNS = 40;
export declare const MAX_ABOUT = 2000;
export declare function normalize(value: unknown, updatedAt?: number): Person;
export declare function read(): Person;
/**
 * Changes the fields given and leaves the rest alone, so the model recording a name cannot wipe
 * what the person wrote about themselves. An empty string clears a field on purpose.
 */
export declare function save(patch: unknown, now?: number): Person;
/** True when there is nothing to tell a conversation. */
export declare const unknown: (person: Person) => boolean;
/** Test and shutdown helper; the cache is otherwise keyed on the file it was read from. */
export declare const forget: () => void;
