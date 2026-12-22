"""Print the Telegram message for each new flight deal, and nothing when there is none.

Runs as a Hermes script job (--no-agent): what it prints is delivered as is, silence sends nothing.

2026-12-22: the alert job had sent nothing since 2026-11-27 while its status read "ok" 3,827 times.
It waited for a trip budget and a verified calendar the owner never gave, and the live install also
lacked the file that says where the scanner is. So a deal is now always sent, with what is unknown
written in it, and a scanner that is missing or has stopped is reported once.
"""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

# Installed at ROOT/profiles/PROFILE/scripts/travel-alerts.py, beside travel-scout.py.
HERMES_ROOT = Path(__file__).resolve().parents[3]
TAIPEI = timezone(timedelta(hours=8))
DEAL_AGE = timedelta(hours=24)      # an older fare is too likely gone; covers a night with the computer off
STALLED_AFTER = timedelta(hours=24)  # scans are due every 6 hours and pause 3 after a Google block
EVENT_LENGTH = 27  # characters of the first conflict shown: a whole deal stays within phone-check.py's 14 lines
KEEP_SENT = 200


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scout = load(Path(__file__).with_name("travel-scout.py"), "travel_scout")


def local(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(TAIPEI)


def calendar_line(root, start, end):
    """What the calendar holds on the trip's days; an empty answer is never called free."""
    tool = root / "shared/travel-workflow/calendar-check.py"
    calendar = scout.read_object(root / "shared/annual-schedule/calendar.json")
    if not tool.is_file() or not calendar:
        return "📅 行程未確認（讀不到行事曆）"
    events, gaps = load(tool, "calendar_check").check(calendar, date.fromisoformat(start), date.fromisoformat(end))
    if events:
        first = events[0].split("，")[0]
        first = first if len(first) <= EVENT_LENGTH else first[:EVENT_LENGTH - 1] + "…"
        return f"📅 撞到 {len(events)} 件事{'，最早' if len(events) > 1 else ''}：{first}"
    return "📅 行事曆不完整，有沒有空未確認" if gaps else "📅 行事曆沒排事"


def budget_of(root):
    """The owner's whole-trip budget in TWD, or None when never given."""
    budget = scout.read_object(root / "shared/travel-workflow/preferences.json").get("budget")
    if not isinstance(budget, dict) or budget.get("scope") != "entire_trip" or budget.get("currency") != "TWD":
        return None
    amount = budget.get("amount")
    return amount if type(amount) in (int, float) and 0 < amount < float("inf") else None


def budget_line(root, price, travelers):
    money = load(root / "shared/travel-workflow/travel_money.py", "travel_money").money
    budget, fares = budget_of(root), round(price * travelers)
    if budget is None:
        return "💰 預算未確認（還沒設定）"
    return f"💰 {travelers} 人機票 {money(fares)}，{'超過' if fares > budget else ''}預算 {money(budget)}"


def deal_text(root, row, travelers):
    message = json.loads(row["message"])
    data = message["data"]
    # The body opens with the route and price, so the title would only say them twice.
    seen = f"🕒 {local(row['createdAt']):%m/%d %H:%M} 的價格"
    lines = [f"✈️ {message['body']}",
             calendar_line(root, data["outboundDate"], data["returnDate"]),
             budget_line(root, row["price"], travelers),
             f"{seen}・[看航班、訂票]({message['url']})" if message.get("url") else seen]
    return "\n".join(lines)


def stalled_text(last):
    seen = f"最後一次成功：{local(last):%m/%d %H:%M}" if last else "找不到掃描資料"
    return f"⚠️ 機票好價提醒停了\n{seen}\n這段期間不會有促銷通知。\n恢復後會自動繼續，不會重複提醒。"


def collect(root, state, now):
    """The messages to send now, and the state to keep. Reads only."""
    sent = list(state.get("sent", []))
    messages, last, watching = [], None, True
    database = scout.scanner_database(root)
    if database:
        try:
            with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
                db.row_factory = sqlite3.Row
                watching, last = db.execute("SELECT COUNT(*), MAX(lastScanAt) FROM watches WHERE active = 1").fetchone()
                rows = db.execute("""SELECT a.eventKey, a.price, a.message, a.createdAt
                    FROM alerts a JOIN watches w ON w.id = a.watchId
                    WHERE w.active = 1 AND a.kind = 'deal' AND a.createdAt >= ? ORDER BY a.createdAt, a.id""",
                    (scout.utc_millis(now - DEAL_AGE),)).fetchall()
                travelers = scout.scanner_settings(database.parent).get("travelers", 1)
                today = now.astimezone(TAIPEI).date().isoformat()
                for row in rows:
                    if row["eventKey"] in sent:
                        continue
                    sent.append(row["eventKey"])
                    if json.loads(row["message"])["data"]["outboundDate"] > today:
                        messages.append(deal_text(root, row, travelers))
        except sqlite3.OperationalError as error:
            if "locked" in str(error) or "busy" in str(error):
                return [], state  # the scanner is writing; the next run reads it
            last = None
    # No active watch is the owner's choice, not a fault.
    stalled = bool(watching) and (last is None or now - local(last) > STALLED_AFTER)
    if stalled and not state.get("stalled"):
        messages.append(stalled_text(last))
    return messages, {"sent": sent[-KEEP_SENT:], "stalled": stalled}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=HERMES_ROOT, help="Hermes root directory.")
    parser.add_argument("--dry-run", action="store_true", help="print without recording anything as sent")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    path = args.root / "shared/travel-workflow/alerts-state.json"
    messages, state = collect(args.root, scout.read_object(path), datetime.now(timezone.utc))
    if not args.dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_suffix(".tmp")
        fresh.write_text(json.dumps(state, indent=1), encoding="utf-8")
        fresh.replace(path)
    if messages:
        print("\n\n———\n\n".join(messages))


if __name__ == "__main__":
    main()
