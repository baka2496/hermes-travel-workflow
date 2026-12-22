import { test } from 'vitest';
import assert from 'node:assert/strict';
import { backgroundPausedUntil, pauseAfterBlock, type GooglePause } from './google-pause';

const HOUR = 3_600_000;
const start = Date.parse('2026-12-22T00:00:00Z');
const none: GooglePause = { blockedUntil: null, backgroundUntil: null, blockStreak: 0 };
const hours = (state: GooglePause, now: number) => (Date.parse(state.backgroundUntil!) - now) / HOUR;

test('each block right after a pause doubles the next one, up to a day', () => {
  let state = none;
  let now = start;
  const pauses: number[] = [];
  for (let block = 0; block < 6; block++) {
    state = pauseAfterBlock(state, false, now);
    pauses.push(hours(state, now));
    // Someone asking for a price is never turned away longer than the first pause.
    assert.equal(Date.parse(state.blockedUntil!) - now, 3 * HOUR);
    now = Date.parse(state.backgroundUntil!) + 15 * 60_000;
  }
  assert.deepEqual(pauses, [3, 6, 12, 24, 24, 24]);
});

test('a calm day starts over', () => {
  const first = pauseAfterBlock(pauseAfterBlock(none, false, start), false, start + 4 * HOUR);
  assert.equal(first.blockStreak, 2);
  const later = Date.parse(first.backgroundUntil!) + 25 * HOUR;
  assert.equal(hours(pauseAfterBlock(first, false, later), later), 3);
});

test('a block met during a pause is the same one, and never shortens it', () => {
  const twice = pauseAfterBlock(pauseAfterBlock(none, false, start), false, start + 4 * HOUR);
  const during = pauseAfterBlock(twice, false, start + 5 * HOUR);
  assert.equal(during.blockStreak, 2);
  assert.equal(during.backgroundUntil, twice.backgroundUntil);
});

test('a limit pauses 20 minutes and adds nothing to the streak', () => {
  const limited = pauseAfterBlock(none, true, start);
  assert.equal(Date.parse(limited.backgroundUntil!) - start, 20 * 60_000);
  assert.equal(limited.blockStreak, 0);
});

test('a state saved before this change still pauses the background', () => {
  const old: GooglePause = { ...none, blockedUntil: new Date(start + HOUR).toISOString() };
  assert.equal(backgroundPausedUntil(old, start), old.blockedUntil);
  assert.equal(backgroundPausedUntil(old, start + 2 * HOUR), null);
});
