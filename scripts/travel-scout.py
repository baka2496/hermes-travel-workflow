import argparse
import json
import math
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path


# Installed at ROOT/profiles/PROFILE/scripts/travel-scout.py.
HERMES_ROOT = Path(__file__).resolve().parents[3]
SCAN_AGE = timedelta(hours=12)
PREF_KEYS = (
    "departAfter", "departBefore", "checkedBag", "bagFeeEstimate", "minStars",
    "minRating", "maxPerPerson", "oneTicketPremium", "nonSmoking", "hotelCheckIn",
    "hotelCheckOut",
)


def read_object(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def scanner_settings(data_dir):
    saved = read_object(data_dir / "settings.json")
    settings = {}
    travelers = saved.get("travelers")
    if type(travelers) is int and travelers > 0:
        settings["travelers"] = travelers
    prefs = saved.get("prefs")
    if isinstance(prefs, dict):
        settings["prefs"] = {
            key: prefs[key] for key in PREF_KEYS
            if key in prefs and type(prefs[key]) in (str, int, float, bool, type(None))
            and (type(prefs[key]) is not float or math.isfinite(prefs[key]))
        }
        if "maxPerPerson" in settings["prefs"]:
            settings["maxPerPerson_scope"] = "flight_and_stay_per_person"
    return settings


def utc_millis(value):
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def snapshot(db, cutoff, current, today, data_dir):
    watches = [dict(row) for row in db.execute("""
        SELECT id, origin, originLabel, regionLabel, tripLength, currency, lastScanAt
        FROM watches WHERE active = 1 ORDER BY id LIMIT 25
    """)]
    for watch in watches[:24]:
        scan = watch["lastScanAt"]
        watch["observations"] = []
        if scan and cutoff <= scan <= current:
            watch["observations"] = [dict(row) for row in db.execute("""
                SELECT city, outboundDate, returnDate, stops, duration, price, currency, scannedAt
                FROM observations WHERE watchId = ? AND scannedAt = ? AND outboundDate > ?
                ORDER BY price, id LIMIT 3
            """, (watch["id"], scan, today))]
    return {
        "status": "ok" if watches else "empty",
        "source": "trip_agent_flight_observations",
        "scanner_settings": scanner_settings(data_dir),
        "active_watches": watches[:24],
        "active_watches_truncated": len(watches) > 24,
    }


def scanner_database(root):
    """This installation's scanner database, or None when it has none or it belongs to another."""
    scanner = read_object(root / "shared/travel-workflow/runtime.json").get("scanner_dir")
    if not isinstance(scanner, str) or not Path(scanner).is_absolute():
        return None
    data_dir = Path(scanner) / "data"
    owner = read_object(data_dir / "workflow-owner.json").get("hermes_root")
    if not isinstance(owner, str) or not Path(owner).is_absolute() or Path(owner).resolve() != root.resolve():
        return None
    database = data_dir / "trip-bot.db"
    return database if database.is_file() else None


def main():
    parser = argparse.ArgumentParser(description="Read saved Trip Agent flight observations.")
    parser.add_argument("--snapshot", action="store_true", help="Show active watches and fresh saved observations (the default).")
    parser.add_argument("--root", type=Path, default=HERMES_ROOT, help="Hermes root directory.")
    args = parser.parse_args()

    result = {"status": "no_source", "source": "trip_agent_scanner"}
    database = scanner_database(args.root)
    if database:
        now = datetime.now(timezone.utc)
        today = now.astimezone(timezone(timedelta(hours=8))).date().isoformat()
        try:
            with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
                db.row_factory = sqlite3.Row
                deadline = time.monotonic() + 1.0
                db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
                db.execute("BEGIN")
                result = snapshot(db, utc_millis(now - SCAN_AGE), utc_millis(now), today, database.parent)
        except (OSError, sqlite3.Error):
            pass
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
