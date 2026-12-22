import hashlib
import importlib.util
import json
import re
import sqlite3
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import scratch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))


def stamp(when):
    return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ScannerFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(scratch.new_dir("hermes-scout-test-"))
        self.scanner = self.root / "scanner"
        self.data = self.scanner / "data"
        self.data.mkdir(parents=True)
        (self.data / "workflow-owner.json").write_text(json.dumps({"hermes_root": str(self.root)}), encoding="utf-8")
        self.put("shared/travel-workflow/runtime.json", {"scanner_dir": str(self.scanner), "timezone": "Asia/Taipei"})
        self.now = datetime.now(timezone.utc)
        self.start = (self.now + timedelta(days=40)).date()

    def put(self, name, value):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(value), encoding="utf-8")

    def run_script(self, name, *args):
        return subprocess.run([sys.executable, str(REPO / "scripts" / name), "--root", str(self.root), *args],
                              text=True, encoding="utf-8", capture_output=True, check=True).stdout

    def database(self, *, scanned=timedelta(0)):
        source = (REPO / "scanner/src/store.ts").read_text(encoding="utf-8")
        schema = re.search(r"const SCHEMA = `([\s\S]*?)`;", source).group(1)
        database = self.data / "trip-bot.db"
        last, stale = stamp(self.now - scanned), stamp(self.now - timedelta(hours=13))
        future = (self.now + timedelta(days=10)).date().isoformat()
        with sqlite3.connect(database) as db:
            db.executescript(schema)
            db.execute("INSERT INTO watches (id, origin, originLabel, region, regionLabel, tripLength, nextScanAt, lastScanAt) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ("sample", "TPE", "Taipei", "Japan", "Japan", "7", last, last))
            for price, at in [(9000, last), (1000, stale)]:
                db.execute("INSERT INTO observations (watchId, city, outboundDate, returnDate, stops, price, currency, scannedAt) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ("sample", "Tokyo", future, future, 0, price, "TWD", at))
        db.close()
        return database

    def alert(self, key, *, kind="deal", age=timedelta(0), start=None, price=14996):
        start = start or self.start
        message = {"title": f"{key} NT$14,996・週末促銷", "url": "https://www.google.com/travel/flights?q=x",
                   # As dealMessage() in scanner/src/deals/message.ts writes it, with a hotel.
                   "body": f"台北 → {key} 來回 NT$14,996\n03/13–03/15・轉機 1 次\n📉 比平常便宜 NT$6,708\n（常見價 NT$21,704）\n\n🏨 住宿參考 ⭐4\n"
                           "KOKO HOTEL Asahikawa Station\n每晚 NT$1,149・2晚 NT$2,298\n含機票約 NT$17,294\n\n1 人來回、房價 2 人計，訂前請再確認。",
                   "data": {"outboundDate": start.isoformat(), "returnDate": (start + timedelta(days=2)).isoformat()}}
        at = stamp(self.now - age)
        db = sqlite3.connect(self.data / "trip-bot.db")
        with db:
            db.execute("INSERT INTO alerts (watchId, kind, city, price, eventKey, message, createdAt, nextAttemptAt) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       ("sample", kind, "Asahikawa", price, key, json.dumps(message, ensure_ascii=False), at, at))
        db.close()


class ScoutTests(ScannerFixture):
    def snapshot(self):
        return json.loads(self.run_script("travel-scout.py", "--snapshot"))

    def test_fresh_snapshot_is_read_only(self):
        database = self.database()
        before = hashlib.sha256(database.read_bytes()).digest()
        snapshot = self.snapshot()
        self.assertEqual(snapshot["status"], "ok")
        self.assertEqual([row["price"] for row in snapshot["active_watches"][0]["observations"]], [9000])
        self.assertEqual(hashlib.sha256(database.read_bytes()).digest(), before)

    def test_empty_and_missing_sources(self):
        self.assertEqual(self.snapshot()["status"], "no_source")
        self.assertFalse((self.data / "trip-bot.db").exists())
        db = sqlite3.connect(self.database())
        with db:
            db.execute("UPDATE watches SET active = 0")
        db.close()
        self.assertEqual(self.snapshot()["status"], "empty")

    def test_another_installation_cannot_read_the_database(self):
        self.database()
        for owner in [{}, {"hermes_root": str(self.root / "someone-else")}]:
            (self.data / "workflow-owner.json").write_text(json.dumps(owner), encoding="utf-8")
            self.assertEqual(self.snapshot()["status"], "no_source")


class AlertTests(ScannerFixture):
    """2026-12-22: 25 days without one deal sent, because a budget and a full calendar were required."""

    def setUp(self):
        super().setUp()
        for name in ("calendar-check.py", "travel_money.py"):
            (self.root / "shared/travel-workflow" / name).write_bytes((REPO / "scripts" / name).read_bytes())

    def alerts(self, *args):
        return self.run_script("travel-alerts.py", *args)

    def test_a_deal_is_sent_without_budget_or_calendar_and_says_so(self):
        self.put("shared/travel-workflow/preferences.json", {"budget": None})
        self.put("shared/annual-schedule/calendar.json", {"events": [], "coverage": {"status": "partial", "unknown_ranges": [
            {"start": "2026-01-01", "end_exclusive": "2040-01-01", "domains": ["personal"]}]}})
        self.database()
        self.alert("旭川")
        text = self.alerts()
        self.assertIn("✈️ 台北 → 旭川 來回 NT$14,996", text)
        self.assertEqual(text.count("NT$14,996"), 1)
        self.assertIn("預算未確認", text)
        self.assertIn("有沒有空未確認", text)
        self.assertIn("的價格・[看航班、訂票](https://", text)

    def test_missing_preferences_and_calendar_files_do_not_stop_a_deal(self):
        self.database()
        self.alert("旭川")
        text = self.alerts()
        self.assertIn("旭川", text)
        self.assertIn("行程未確認", text)

    def test_each_deal_is_sent_once_and_a_dry_run_records_nothing(self):
        self.database()
        self.alert("旭川")
        self.assertIn("旭川", self.alerts("--dry-run"))
        self.assertIn("旭川", self.alerts())
        self.assertEqual(self.alerts(), "")
        self.alert("大分")
        again = self.alerts()
        self.assertIn("大分", again)
        self.assertNotIn("→ 旭川", again)

    def test_old_departed_and_other_alerts_stay_silent(self):
        self.database()
        self.alert("過期", age=timedelta(hours=25))
        self.alert("出發了", start=self.now.date() - timedelta(days=1))
        self.alert("每日清單", kind="digest")
        self.assertEqual(self.alerts(), "")

    def test_calendar_conflicts_are_listed(self):
        self.put("shared/annual-schedule/calendar.json", {"events": [
            {"name": "期末考", "start": f"{self.start.isoformat()}T09:00:00+08:00", "end": f"{self.start.isoformat()}T12:00:00+08:00", "busy_status": "busy"}]})
        self.database()
        self.alert("旭川")
        text = self.alerts()
        self.assertIn("撞到 1 件事：", text)
        self.assertIn("期末考", text)

    def test_the_longest_deal_fits_the_phone_rules(self):
        # 2026-12-22: the first live alert was 17 phone lines, over the 14 every travel message keeps to.
        spec = importlib.util.spec_from_file_location("phone_check", REPO / "scripts/phone-check.py")
        phone = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(phone)
        self.put("shared/annual-schedule/calendar.json", {"events": [
            {"name": f"普通物理實驗期末考與器材歸還暨下學期分組座談會議及全系師生聯合期末成果發表餐會{n}", "start": f"{self.start.isoformat()}T{n:02}:00:00+08:00", "end": f"{self.start.isoformat()}T{n:02}:50:00+08:00", "busy_status": "busy"} for n in range(9, 21)]})
        self.put("shared/travel-workflow/preferences.json", {"budget": {"amount": 25000, "currency": "TWD", "scope": "entire_trip"}})
        (self.data / "settings.json").write_text(json.dumps({"travelers": 2}), encoding="utf-8")
        self.database()
        self.alert("旭川")
        text = self.alerts()
        self.assertIn("撞到 12 件事，最早：", text)
        self.assertIn("…\n", text)
        self.assertEqual([p for p in phone.check(text)["problems"] if p["kind"] in ("too_long", "long_line")], [], text)

    def test_a_given_budget_is_compared_for_the_whole_party(self):
        (self.data / "settings.json").write_text(json.dumps({"travelers": 2}), encoding="utf-8")
        self.database()
        for key, amount, wanted in [("a", 25000, "，超過預算 NT$25,000"), ("b", 45000, "，預算 NT$45,000")]:
            self.put("shared/travel-workflow/preferences.json", {"budget": {"amount": amount, "currency": "TWD", "scope": "entire_trip"}})
            self.alert(key)
            text = self.alerts()
            self.assertIn("2 人機票 NT$29,992", text)
            self.assertIn(wanted, text)

    def test_a_stopped_scanner_is_reported_once_until_it_recovers(self):
        database = self.database(scanned=timedelta(hours=25))
        self.assertIn("好價提醒停了", self.alerts())
        self.assertEqual(self.alerts(), "")
        db = sqlite3.connect(database)
        with db:
            db.execute("UPDATE watches SET lastScanAt = ?", (stamp(self.now),))
        self.assertEqual(self.alerts(), "")
        with db:
            db.execute("UPDATE watches SET lastScanAt = ?", (stamp(self.now - timedelta(hours=30)),))
        self.assertIn("好價提醒停了", self.alerts())
        with db:
            db.execute("UPDATE watches SET active = 0")
        db.close()
        self.assertEqual(self.alerts(), "")

    def test_a_missing_source_is_reported_not_silent(self):
        (self.root / "shared/travel-workflow/runtime.json").unlink()
        self.assertIn("找不到掃描資料", self.alerts())
        self.assertEqual(self.alerts(), "")

    def test_messages_fit_a_phone(self):
        spec = importlib.util.spec_from_file_location("phone_check", REPO / "scripts/phone-check.py")
        phone = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(phone)
        self.database()
        self.alert("旭川")
        for line in self.alerts().splitlines():
            shown = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
            width = sum(1 if ord(c) < 0x2E80 else 2 for c in shown)
            self.assertLessEqual(width, phone.LINE_WIDTH, line)


if __name__ == "__main__":
    unittest.main()
