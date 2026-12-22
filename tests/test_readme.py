"""README's install steps point at the repository this checkout came from.

2026-11-20: the account was renamed (baka9881 -> baka2496, 2026-11-18) and the README's
`git clone` line still named the old one.
"""
from pathlib import Path
import re
import subprocess
import unittest

REPO = Path(__file__).resolve().parents[1]


def origin_repo():
    """"owner/name" of this checkout's GitHub origin, or None when there is none."""
    try:
        url = subprocess.run(["git", "-C", str(REPO), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    return found.group(1).lower() if found else None


class ReadmeTests(unittest.TestCase):
    def test_clone_url_is_this_repository(self):
        clones = re.findall(r"git clone https://github\.com/([^/\s]+/[^/\s]+?)(?:\.git)?\s", (REPO / "README.md").read_text(encoding="utf-8"))
        self.assertTrue(clones, "README has no git clone line")
        expected = origin_repo()
        if expected is None:
            self.skipTest("no GitHub origin to compare with")
        self.assertEqual({c.lower() for c in clones}, {expected})


class BackgroundScanClaimTests(unittest.TestCase):
    """2026-12-23: both READMEs said flights and hotels were rescanned every 15 minutes.

    The job only wakes every 15 minutes; each region is due again after `intervalHours`, and hotel
    lists are looked up on request.
    """

    READMES = {"README.md": "about every {} hours", "README.zh-TW.md": "約每 {} 小時"}
    # "15-min fares & hotels", "每 15 分鐘…住宿": a quarter-hour hotel scan, in either language.
    HOTELS_EVERY_15 = re.compile(r"15[- ]?(?:min|分).{0,30}(?:hotel|lodging|住宿|查房|飯店)|(?:hotel|lodging|住宿|飯店).{0,30}every 15", re.I)

    def test_scan_interval_matches_the_scanner(self):
        store = (REPO / "scanner/src/store.ts").read_text(encoding="utf-8")
        hours = re.search(r"intervalHours: (\d+)", store)
        self.assertIsNotNone(hours, "store.ts no longer sets a default intervalHours")
        for name, phrase in self.READMES.items():
            text = (REPO / name).read_text(encoding="utf-8")
            self.assertGreaterEqual(text.count(phrase.format(hours.group(1))), 2, name)

    def test_no_quarter_hour_hotel_scan(self):
        for name in self.READMES:
            for line in (REPO / name).read_text(encoding="utf-8").splitlines():
                self.assertIsNone(self.HOTELS_EVERY_15.search(line), f"{name}: {line[:120]}")


if __name__ == "__main__":
    unittest.main()
