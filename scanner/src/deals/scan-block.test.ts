// 2026-12-22: Google blocked the hotel pages, and every fare scan waited with them.
import { afterAll, beforeAll, expect, it } from 'vitest';

// Kept in memory: nothing on disk to clean up. The store reads TRIP_BOT_DB when first imported.
process.env.TRIP_BOT_DB = ':memory:';
let store: typeof import('../store');
let runner: typeof import('./runner');
beforeAll(async () => {
  store = await import('../store');
  runner = await import('./runner');
});
afterAll(() => store.closeStore());

const HOUR = 3_600_000;
const watchFor = (region: string) => store.createWatch({ origin: 'Taipei', originLabel: '台北', region, regionLabel: region, tripLength: 'week' });
const reread = (region: string) => store.findWatch('Taipei', region, 'week')!;

it('waits longer after each scan in a row that read no fares, never past a normal interval', async () => {
  let now = new Date('2026-12-22T00:00:00Z');
  store.updateWatch(watchFor('Korea').id, { nextScanAt: now });
  const waits: number[] = [];
  for (let scan = 0; scan < 5; scan++) {
    expect(await runner.scanDealWatch(reread('Korea'), now, async () => 'Where are you flying from?')).toBeNull();
    const next = reread('Korea').nextScanAt;
    waits.push((next.getTime() - now.getTime()) / HOUR);
    now = next;
  }
  expect(waits).toEqual([1, 2, 4, 6, 6]);
});

it('keeps the fares and stops asking for hotels when Google blocks a hotel page, then has the caller pause', async () => {
  const watch = watchFor('Japan');
  const now = new Date('2026-12-22T00:00:00Z');
  store.updateWatch(watch.id, { nextScanAt: now });
  const stay = { outboundDate: '2027-03-13', returnDate: '2027-03-15', stops: 0, duration: null, currency: 'TWD' };
  const usual = { Osaka: 12000, Tokyo: 12000, Sapporo: 9000, Nagoya: 9000 };
  for (let day = 1; day <= 5; day++) {
    store.addObservations(Object.entries(usual).map(([city, price]) => ({ watchId: watch.id, city, price, ...stay,
      scannedAt: new Date(now.getTime() - day * 24 * HOUR) })));
  }
  const card = (city: string, price: string) => `${city}\nMar 13 – 15, 2027\nNonstop\n2 hr 30 min\nNT$${price}`;
  const page = [card('Osaka', '6,000'), card('Tokyo', '6,100'), card('Sapporo', '9,000'), card('Nagoya', '9,000')].join('\n');
  let asked = 0;
  await expect(runner.scanDealWatch(reread('Japan'), now, async () => page, async () => {
    asked++;
    throw new runner.GoogleBlockedError();
  })).rejects.toThrow(runner.GoogleBlockedError);
  expect(asked).toBe(1);
  expect(store.recentAlerts({ kind: 'deal', since: new Date('2026-12-01') }).map(alert => alert.city).sort()).toEqual(['Osaka', 'Tokyo']);
  expect(reread('Japan')).toMatchObject({ failureCount: 0, lastScanAt: now });
});
