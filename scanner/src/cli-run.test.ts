// The command line run for real against a data folder of its own (TRIP_BOT_DATA, TRIP_BOT_DB): the
// commands that need no web page. Added with the 2026-11-20 refactor of cli.ts.
import { afterAll, test } from 'vitest';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const scanner = fileURLToPath(new URL('..', import.meta.url));
const tsx = join(scanner, 'node_modules', 'tsx', 'dist', 'cli.mjs');
// One folder for this file's runs, removed afterwards (only this folder, which the tests made).
const folder = mkdtempSync(join(tmpdir(), 'trip-bot-cli-test-'));
afterAll(() => rmSync(folder, { recursive: true, force: true }));

function deals(data: string, ...args: string[]) {
  const run = spawnSync(process.execPath, [tsx, join(scanner, 'src', 'cli.ts'), ...args], {
    cwd: scanner, encoding: 'utf8', timeout: 60_000,
    env: { ...process.env, TRIP_BOT_DATA: data, TRIP_BOT_DB: join(data, 'trip-bot.db') },
  });
  return { status: run.status, stdout: run.stdout.trim(), stderr: run.stderr.trim() };
}
const fresh = (name: string) => mkdtempSync(join(folder, `${name}-`));

test('settings: party size and preferences are saved and read back', { timeout: 60_000 }, () => {
  const data = fresh('settings');
  assert.match(deals(data, 'travelers').stdout, /目前設定 1 人同行（1 間房）/);
  assert.match(deals(data, 'travelers', '3').stdout, /已設定 3 人同行/);
  assert.match(deals(data, 'travelers').stdout, /目前設定 3 人同行（2 間房）/);
  assert.match(deals(data, 'prefs', 'minRating', '4.2').stdout, /評分 4\.2 以上/);
  const saved = JSON.parse(readFileSync(join(data, 'settings.json'), 'utf8'));
  assert.deepEqual(saved, { travelers: 3, prefs: { minRating: 4.2 } });
});

test('nothing saved yet: the commands say so', { timeout: 60_000 }, () => {
  const data = fresh('empty');
  assert.match(deals(data, 'watches').stdout, /目前沒有在盯的行程/);
  assert.match(deals(data, 'report').stdout, /目前沒有啟用中的掃描地區/);
  const rooms = deals(data, 'rooms', '1');
  assert.equal(rooms.status, 1);
  assert.match(rooms.stderr, /還沒有住宿清單/);
  assert.match(deals(data, 'hotels-for', 'T1').stderr, /還沒有指定日期的行程/);
});

test('an unreadable watch list stops the command and is not written over', { timeout: 60_000 }, () => {
  const data = fresh('broken');
  const path = join(data, 'trip-watches.json');
  writeFileSync(path, '[{"id": 1, "city": "Osaka"');
  for (const args of [['watches'], ['unwatch', '1']]) {
    const run = deals(data, ...args);
    assert.equal(run.status, 1, args.join(' '));
    assert.match(run.stderr, /trip-watches\.json 讀不懂/);
  }
  assert.equal(readFileSync(path, 'utf8'), '[{"id": 1, "city": "Osaka"');
});

test('an unreadable settings file is reported, not taken as one traveller', { timeout: 60_000 }, () => {
  const data = fresh('settings-broken');
  writeFileSync(join(data, 'settings.json'), '{"travelers": 2,');
  const run = deals(data, 'travelers');
  assert.equal(run.status, 1);
  assert.match(run.stderr, /settings\.json 讀不懂/);
});

test('--check keeps the message for the rule check and prints only the verdict', { timeout: 60_000 }, () => {
  const data = fresh('check');
  const run = deals(data, 'watches', '--check');
  assert.equal(run.stdout, '✓');
  assert.equal(run.status, 0);
});

// Another agent's Kanban card asks for prices with `plan` (2026-11-21: a card answered from airline home
// pages because `trip` replaces the user's Telegram list). Bad input stops before any lookup.
test('plan: checks the city, dates and party size before looking anything up', { timeout: 60_000 }, () => {
  const data = fresh('plan');
  for (const args of [['plan'], ['plan', '大阪', '2027-01-24', '2027-01-19'], ['plan', '大阪', '2020-01-19', '2020-01-24'],
    ['plan', '大阪', '2027-01-19', '2027-01-24', '0'], ['plan', '大阪', '2027-01-19', '2027-01-24', 'two']]) {
    const run = deals(data, ...args);
    assert.equal(run.status, 1, args.join(' '));
    assert.match(run.stderr, /用法：plan|出發日已經過了|人數請用 1 到 9/, args.join(' '));
  }
  assert.deepEqual(readdirSync(data).filter(name => /^last-/.test(name)), []);
});

// What `plan` must leave alone: the user's T1, hotel list and buttons, and the saved party size.
test('plan saves no list, buttons or party size', () => {
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  const start = source.indexOf('async function planForCard');
  const body = source.slice(start, source.indexOf('\n}\n', start));
  assert.ok(start > 0);
  for (const writer of ['lastTripFile.write', 'saveListedHotels', 'settingsFile.write', 'lastHotelsFile.write']) assert.ok(!body.includes(writer), writer);
  assert.match(body, /out\.keyboard = \[\]/);
  assert.match(source, /command === 'plan'\) await planForCard\(/);
  assert.doesNotMatch(source.slice(source.indexOf("command === 'plan'"), source.indexOf("command === 'watch'")), /saveListedHotels/);
});

// 2026-11-21: a card added the bags to a total that already held them (NT$35,825 → NT$39,425).
test('plan says its totals already hold the bags', () => {
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  const start = source.indexOf('async function planForCard');
  assert.match(source.slice(start, source.indexOf('\n}\n', start)), /say\(PLAN_TOTAL_NOTE\)/);
  assert.ok(source.includes('PLAN_TOTAL_NOTE = ') && source.includes('不要再加'));
  // 2026-11-21: no bag line, and the user was not told the total left the bags out; but a full-service
  // pair has no bag line because its fare holds the bags.
  assert.ok(source.includes('總價沒含托運行李') && source.includes('未含托運行李'));
  assert.ok(source.includes('一般航空，票價已含托運行李') && source.includes('這次沒讀到訂票頁」或「沒有符合時段的航班'));
});

// 2026-11-21: plan read no flights once and the card said 「遠期尚未開賣」 with hotels nobody looked up.
test('plan says no flights read is not "not on sale" and hotels are unchecked', () => {
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  const start = source.indexOf('async function planForCard');
  const body = source.slice(start, source.indexOf('\n}\n', start));
  const from = body.indexOf('!found?.flights.length');
  const noFlights = body.slice(from, body.indexOf('return;', from));
  assert.match(noFlights, /say\(PLAN_NO_FLIGHTS_NOTE\)/);
  assert.ok(source.includes('不是還沒開賣') && source.includes('不要自己挑飯店'));
});

// 2026-11-21: a card's plan met Google's limit ("Oops, something went wrong" on every search) right after
// a background run, and the background kept loading Google through it. After a user lookup, and during a
// pause, the background leaves Google alone.
test('the background steps aside after a user lookup and during a Google pause', { timeout: 60_000 }, () => {
  for (const [state, wanted] of [
    [{ userLookupAt: new Date().toISOString() }, /waiting: a user lookup ran at/],
    [{ blockedUntil: new Date(Date.now() + 600_000).toISOString() }, /paused until .* after a Google block/],
  ] as const) {
    const data = fresh('pause');
    writeFileSync(join(data, 'jobs-state.json'), JSON.stringify(state));
    for (const command of ['jobs', 'tick']) {
      const run = deals(data, command);
      assert.equal(run.status, 0, `${command}: ${run.stderr}`);
      assert.match(run.stdout, wanted, command);
    }
  }
});

// 2026-11-22: runJobs wrote back the state it had read at its start, erasing the pause a card's plan had
// noted meanwhile, and the next run went straight back to Google.
test('a background run saves onto the newest state', () => {
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  const start = source.indexOf('async function runJobs');
  const jobs = source.slice(start, source.indexOf('\n}\n', start));
  assert.doesNotMatch(jobs, /writeJobsState\(state\)/);
  assert.match(jobs, /writeJobsState\(\{ \.\.\.readJobsState\(\), lastWatchCheck:/);
});

// 2026-12-22: hotel lists nobody had opened were prepared after every scan (about 90 pages against the
// scan's 3). Google blocked that step from 12-02 on, right after each pause, and the fare scans waited too.
test('the background opens no hotel lists', () => {
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  for (const name of ['async function runJobs', 'async function tick']) {
    const start = source.indexOf(name);
    assert.ok(start > 0, name);
    assert.doesNotMatch(source.slice(start, source.indexOf('\n}\n', start)),
      /cachedStays|verifiedStays|checkHotelRooms|bookingRoomsFor|captureHotelList|listHotels|cachedFlights|checkAll|spawnSync|selfCheck|profileHotels/, name);
  }
});

test('a lookup someone waits on is noted; a limit pauses the background and plan says when to retry', () => {
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  assert.match(source, /const USER_LOOKUPS = new Set\(\['trip', 'plan', 'hotels-for', 'rooms'/);
  assert.match(source, /if \(USER_LOOKUPS\.has\(command\) && !checkOnly\) noteUserLookup\(\);/);
  for (const name of ['async function runJobs', 'async function tick']) {
    const start = source.indexOf(name);
    assert.match(source.slice(start, start + 200), /backgroundPause\(/, name);
  }
  const start = source.indexOf('async function planForCard');
  const plan = source.slice(start, source.indexOf('\n}\n', start));
  assert.match(plan, /if \(!isBlocked\(error\)\) throw error;\s+noteBlocked\(error\);/);
  assert.match(plan, /planLimitedNote\(found\.limitedMinutes\)/);
  assert.ok(source.includes('不用查原因') && source.includes('這張卡不要重跑') && !source.includes('分鐘後再跑一次 plan'));
  // A limit does not message the user; a block still does.
  assert.match(source, /noteBlocked\(error\) && !isLimited\(error\)\) await sendAlert/);
});

test('migrate-db imports overseas profiles/cache into trip-bot.db while skipping Taiwan profiles and contaminated caches', { timeout: 60_000 }, () => {
  const data = fresh('migrate-db');
  const cacheDir = join(data, 'cache');
  mkdirSync(cacheDir, { recursive: true });
  const nowIso = new Date().toISOString();
  writeFileSync(join(data, 'hotel-profiles.json'), JSON.stringify({
    apa: { name: 'APA Hotel Osaka Higobashi Ekimae', hotelUrl: 'https://www.booking.com/hotel/jp/apa.en-gb.html', rooms: [], fetchedAt: nowIso },
    yisu: { name: 'Yi Su Hotel', hotelUrl: 'https://www.booking.com/hotel/tw/yi-su-taipei-taipei5.en-gb.html', rooms: [], fetchedAt: nowIso },
  }));
  const taipeiTs = Buffer.from('\x08\x01\x12#108, Wanhua District, Taipei City', 'utf8').toString('base64url');
  const osakaTs = Buffer.from('\x08\x01\x12\x0f/m/0dqyw: Osaka', 'utf8').toString('base64url');
  writeFileSync(join(cacheDir, 'stays-0123456789abcdef.json'), JSON.stringify({
    savedAt: nowIso,
    key: [{ city: 'Osaka', outboundDate: '2027-06-12', returnDate: '2027-06-16' }, 'TWD', 'TW', 15, 8, true],
    value: {
      picks: [
        { hotel: { name: 'Yi Su Hotel', link: `https://www.google.com/travel/search?ts=${taipeiTs}` }, nightly: 1791, note: '✅ 雙人房', sites: [] },
        { hotel: { name: 'APA Hotel Osaka Higobashi Ekimae', link: `https://www.google.com/travel/search?ts=${osakaTs}` }, nightly: 1954, note: '✅ 雙人房', sites: [] },
      ],
      shared: [],
    },
  }));
  const run = deals(data, 'migrate-db');
  assert.equal(run.status, 0, run.stderr);
  assert.match(run.stdout, /匯入飯店檔 1 筆（略過台灣 1 筆/);
  assert.match(run.stdout, /匯入有效快取 1 筆/);
});

// 2026-11-22: plan printed 「分開訂可省 NT$38,423」 on a NT$13,237 fare: the difference was absolute, so
// separate tickets that cost NT$38,423 more were called a saving.
test('a saving is only claimed when the other way to buy is really cheaper', () => {
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /Math\.abs\(buy\.other\.price - buy\.chosen\.price\)/);
  assert.match(source, /const saving = buy\.other \? buy\.other\.price - buy\.chosen\.price : 0;/);
  assert.match(source, /分開訂兩張票\$\{saving > 0 \? `・省 \$\{money\(saving, currency\)\}`/);
  assert.match(source, /separateTickets && saving < 0 \? `分開訂可省 \$\{money\(-saving, currency\)\}`/);
});

test('plan fails fast with Google rate-limit note when jobs-state.json blockedUntil is active', { timeout: 30_000 }, () => {
  const data = fresh('plan-blocked-fast');
  const futureBlocked = new Date(Date.now() + 25 * 60_000).toISOString();
  writeFileSync(join(data, 'jobs-state.json'), JSON.stringify({
    lastWatchCheck: null,
    blockedUntil: futureBlocked,
    tripPausedUntil: null,
    userLookupAt: null,
  }));
  const t0 = Date.now();
  const run = deals(data, 'plan', 'Okinawa', '2027-01-19', '2027-01-23', '2');
  const elapsedMs = Date.now() - t0;
  assert.equal(run.status, 0, run.stderr);
  assert.match(run.stdout, /Google 暫時限流/);
  assert.ok(elapsedMs < 15_000, `expected fast return without browser launch, took ${elapsedMs}ms`);
});

test('hotels command validates Taiwan city/dates/guests, respects blockedUntil, and isolates Taiwan cache/profiles', { timeout: 30_000 }, () => {
  const data = fresh('hotels-tw');
  for (const args of [['hotels'], ['hotels', '礁溪', '2027-01-24', '2027-01-19'], ['hotels', '礁溪', '2027-01-19', '2027-01-20', '0']]) {
    const bad = deals(data, ...args);
    assert.equal(bad.status, 1, args.join(' '));
    assert.match(bad.stderr, /用法：hotels|人數請用 1 到 9/, args.join(' '));
  }
  const futureBlocked = new Date(Date.now() + 20 * 60_000).toISOString();
  writeFileSync(join(data, 'jobs-state.json'), JSON.stringify({
    lastWatchCheck: null,
    blockedUntil: futureBlocked, tripPausedUntil: null, userLookupAt: null,
  }));
  const run = deals(data, 'hotels', '礁溪', '2027-01-19', '2027-01-20', '2');
  assert.equal(run.status, 0, run.stderr);
  assert.match(run.stdout, /礁溪 住宿/);
  assert.match(run.stdout, /Google 暫時限流/);
  assert.deepEqual(readdirSync(data).filter(name => /^last-/.test(name)), []);
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  assert.match(source, /expectedCountryCode\(stay\.city\) === 'tw' \? 'stays-tw' : 'stays'/);
  assert.match(source, /if \(expectedCountryCode\(stay\.city\) !== 'tw'\) \{\s*saveProfile\(/);
});

// 2026-12-22: the daily check of saved lists nearly went out with the hotel pages; it opens none.
test('saved lists are still checked once a day', { timeout: 60_000 }, () => {
  const data = fresh('daily-check');
  const now = new Date().toISOString();
  mkdirSync(join(data, 'cache'), { recursive: true });
  writeFileSync(join(data, 'cache', 'flights-0123456789abcdef.json'), JSON.stringify({ savedAt: now,
    key: ['Taipei', { city: 'Osaka', outboundDate: '2027-06-12', returnDate: '2027-06-16' }, 'TWD', 'TW'], value: { market: null, flights: [] } }));
  const saved = () => JSON.parse(readFileSync(join(data, 'jobs-state.json'), 'utf8'));
  const first = deals(data, 'jobs');
  assert.equal(first.status, 0, first.stderr);
  assert.equal(saved().lastSelfCheck, now.slice(0, 10));
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  const start = source.indexOf('function savedDataProblems');
  assert.match(source.slice(start, source.indexOf('\n}\n', start)), /auditCache\(\)/);
  assert.match(source, /if \(state\.lastSelfCheck !== today\) \{\s+problems\.push\(\.\.\.savedDataProblems\(\)\);/);
});

// 2026-12-22: the long pause is the background's; someone asking for a price waits 3 hours at most.
test('a long background pause does not turn a user lookup away', { timeout: 60_000 }, () => {
  const data = fresh('long-pause');
  const at = (hours: number) => new Date(Date.now() + hours * 3_600_000).toISOString();
  writeFileSync(join(data, 'jobs-state.json'), JSON.stringify({ blockedUntil: at(-9), backgroundUntil: at(12), blockStreak: 4 }));
  assert.match(deals(data, 'tick').stdout, /tick: paused until .* after a Google block/);
  const source = readFileSync(new URL('./cli.ts', import.meta.url), 'utf8');
  for (const name of ['async function planForCard', 'async function hotelsForCard']) {
    const start = source.indexOf(name);
    const body = source.slice(start, source.indexOf('\n}\n', start));
    assert.match(body, /readJobsState\(\)\.blockedUntil/, name);
    assert.doesNotMatch(body, /backgroundPause/, name);
  }
});
