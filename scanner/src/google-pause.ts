/**
 * How long to leave Google alone after it blocked a lookup.
 *
 * 2026-12-22: from 12-02 on, every block paused the background 3 hours and the first run after it went
 * straight back to the same pages: 109 of 117 pauses were followed by the next block within the hour, for
 * 20 days. So each block that follows a pause doubles the next one. Only the background waits that long:
 * someone asking for a price is turned away for the first 3 hours at most.
 */
const HOUR = 3_600_000;
export const BLOCK_PAUSE_HOURS = 3;
export const LONGEST_PAUSE_HOURS = 24;
// Google's "Oops, something went wrong" on every search lifts within minutes (2026-11-21).
export const LIMIT_PAUSE_MINUTES = 20;
// A block this long after the last pause is a new one, not the same one still on.
const CALM_HOURS = 24;

export interface GooglePause {
  /** No lookup at all, a person's included, until then. */
  blockedUntil: string | null;
  /** No background work until then. */
  backgroundUntil: string | null;
  /** Blocks in a row, each met soon after the last one's pause. */
  blockStreak: number;
}

const time = (at: string | null) => (at ? Date.parse(at) : 0);
/** When the background may read Google again; a state saved before backgroundUntil has only blockedUntil. */
const resumesAt = (state: GooglePause) => Math.max(time(state.blockedUntil), time(state.backgroundUntil));

export function pauseAfterBlock(state: GooglePause, limited: boolean, now = Date.now()): GooglePause {
  const resumes = resumesAt(state);
  const wait = limited ? LIMIT_PAUSE_MINUTES * 60_000 : BLOCK_PAUSE_HOURS * HOUR;
  const paused = resumes > now;
  const streak = resumes + CALM_HOURS * HOUR > now ? state.blockStreak : 0;
  // Met during a pause, or only a limit: the same trouble, so the streak stands.
  const blockStreak = limited ? streak : paused ? Math.max(streak, 1) : streak + 1;
  const background = limited || paused ? wait : Math.min(BLOCK_PAUSE_HOURS * 2 ** (blockStreak - 1), LONGEST_PAUSE_HOURS) * HOUR;
  return {
    blockedUntil: new Date(Math.max(time(state.blockedUntil), now + wait)).toISOString(),
    backgroundUntil: new Date(Math.max(resumes, now + background)).toISOString(),
    blockStreak,
  };
}

/** The end of the background's pause while it lasts, or null. */
export function backgroundPausedUntil(state: GooglePause, now = Date.now()): string | null {
  const resumes = resumesAt(state);
  return resumes > now ? new Date(resumes).toISOString() : null;
}
