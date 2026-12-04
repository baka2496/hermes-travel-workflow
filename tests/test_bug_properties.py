"""Property-based tests turning historical bug fixes into universal invariants.

Each test maps directly to a real bug fixed in git history and exercises it across
hundreds of seeded randomized inputs + boundary examples using tests/_prop.py
(zero external dependencies so CI runs cleanly under stdlib unittest).
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unittest
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
TESTS = Path(__file__).resolve().parent
for p in (str(SCRIPTS), str(TESTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from _prop import booleans, dates, forall, integers, lists, sampled_from, text  # noqa: E402


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


travel_money = _load("prop_travel_money", SCRIPTS / "travel_money.py")
trip_cost = _load("prop_trip_cost", SCRIPTS / "trip-cost.py")
page_evidence = _load("prop_page_evidence", SCRIPTS / "page_evidence.py")
booking_links = _load("prop_booking_links", SCRIPTS / "booking-links.py")
travel = _load("prop_travel", SCRIPTS / "travel.py")
places = _load("prop_places", SCRIPTS / "places.py")
format_plan = _load("prop_format_plan", SCRIPTS / "format-plan.py")
phone_check = _load("prop_phone_check", SCRIPTS / "phone-check.py")
reply_check = _load("prop_reply_check", ROOT / "plugins" / "travel-reply-check" / "__init__.py")


# ---------------------------------------------------------------------------
# A. travel_money.py: price formatting, spoken amounts, budget guard
# ---------------------------------------------------------------------------

class TravelMoneyPropertyTests(unittest.TestCase):
    @forall(
        value=integers(0, 500_000),
        fmt=sampled_from(("NT${comma}", "NTD {comma}", "TWD {comma}", "${comma}", "{comma}元", "{comma} TWD")),
    )
    def test_price_roundtrip_all_currencies(self, value, fmt):
        """2026-11-20 / c129179: money() round-trips through amounts(), and PRICE matches every currency form."""
        formatted = travel_money.money(value)
        self.assertEqual(travel_money.amounts(f"費用 {formatted} 含稅"), [formatted])
        self.assertTrue(travel_money.PRICE.search(formatted))

        rendered = fmt.format(comma=f"{value:,}")
        m = travel_money.PRICE.search(f"特價 {rendered} 起")
        self.assertIsNotNone(m, f"PRICE missed {rendered!r}")
        self.assertEqual(int(re.sub(r"\D", "", m.group(0))), value)

    @forall(
        wan=integers(1, 99),
        qian=integers(1, 9),
        style=sampled_from(("wan_qian", "wan_thousands", "wan_short", "wan_slash_person")),
    )
    def test_spoken_amounts_wan_combinations(self, wan, qian, style):
        """db4a2e0 / b74e794: 1萬5000, 1萬5千, 1萬5, and 1萬5/人 must all parse as wan*10000 + qian*1000."""
        expected = wan * 10000 + qian * 1000
        if style == "wan_qian":
            phrase = f"{wan}萬{qian}千"
        elif style == "wan_thousands":
            phrase = f"{wan}萬{qian}000"
        elif style == "wan_short":
            phrase = f"{wan}萬{qian}"
        else:
            phrase = f"{wan}萬{qian}/人"
        found = travel_money.spoken_amounts(phrase)
        self.assertIn(expected, found, f"phrase={phrase!r} -> {found}")

    @forall(
        wan=integers(1, 20),
        count=integers(1, 9),
        unit=sampled_from(tuple(travel_money.COUNT_WORDS)),
    )
    def test_spoken_amounts_count_word_splits_not_shorthand(self, wan, count, unit):
        """0783149: '4萬2人' must split into 40000 and 2, never 42000."""
        phrase = f"{wan}萬{count}{unit}"
        found = travel_money.spoken_amounts(phrase)
        self.assertIn(wan * 10000, found)
        self.assertIn(count, found)
        self.assertNotIn(wan * 10000 + count * 1000, found)

    @forall(noise=sampled_from(("萬一下雨", "千萬別去", "k2路線", "萬事如意", "千辛萬苦")))
    def test_spoken_amounts_bare_units_never_parse_as_money(self, noise):
        """db4a2e0: bare unit idioms like 萬一/千萬/k2 must not produce a fake budget amount."""
        self.assertEqual(travel_money.spoken_amounts(noise), set())

    @forall(
        claimed=integers(1000, 90000),
        owner_said=integers(1000, 90000),
        has_quote=booleans(),
    )
    def test_owner_budget_and_unsaid_budgets_invariant(self, claimed, owner_said, has_quote):
        """2026-11-25: a budget without the owner's own words is never accepted as confirmed."""
        prefs_no_quote = {"budget": {"amount": claimed}}
        self.assertIsNone(travel_money.owner_budget(prefs_no_quote))

        prefs = {"budget": {"amount": owner_said, "quote": f"預算 {owner_said} 元" if has_quote else "無關文字"}}
        if has_quote:
            self.assertEqual(travel_money.owner_budget(prefs), owner_said)
        else:
            self.assertIsNone(travel_money.owner_budget(prefs))

        reply = f"兩人整趟預算 NT${claimed:,} 規劃如下"
        unsaid = travel_money.unsaid_budgets(reply, [f"我們想抓 {owner_said} 元"], preferences=None)
        if claimed == owner_said:
            self.assertEqual(unsaid, [])
        else:
            self.assertTrue(any(amt == claimed for _, amt in unsaid))


# ---------------------------------------------------------------------------
# B. trip-cost.py: strict parsing, duration math, admission-only FREE
# ---------------------------------------------------------------------------

class TripCostPropertyTests(unittest.TestCase):
    @forall(
        name=sampled_from(("湯屋", "雙人房", "油錢", "停車費", "門票")),
        price=integers(0, 50000),
        count=integers(1, 10),
        mul=sampled_from(("x", "*", "×")),
        prefix=sampled_from(("", "NT$", "$")),
        with_source=booleans(),
        qmark_pos=sampled_from(("none", "name", "price", "count")),
    )
    def test_parse_amount_and_confirmed_invariants(self, name, price, count, mul, prefix, with_source, qmark_pos):
        """2026-11-14: amount == unit * count; any '?' or missing @https forces confirmed=False."""
        n_part = f"{name}?" if qmark_pos == "name" else name
        p_part = f"{prefix}{price:,}" + ("?" if qmark_pos == "price" else "")
        c_part = f"{mul}{count}" + ("？" if qmark_pos == "count" else "")
        src_part = "@https://example.com/rates" if with_source else ""
        item = trip_cost.parse(f"{n_part}={p_part}{c_part}{src_part}")

        self.assertEqual(item["unit"], price)
        self.assertEqual(item["count"], count)
        self.assertEqual(item["amount"], price * count)
        self.assertEqual(item["name"], name)
        expected_confirmed = with_source and (qmark_pos == "none")
        self.assertEqual(item["confirmed"], expected_confirmed)

    @forall(
        name=sampled_from(("湯屋", "門票", "雙人房")),
        price=integers(1, 20000),
        mul=sampled_from(("x", "*", "×")),
    )
    def test_parse_rejects_zero_count(self, name, price, mul):
        """03629e9: count == 0 must raise ArgumentTypeError instead of understating the total."""
        with self.assertRaises(argparse.ArgumentTypeError):
            trip_cost.parse(f"{name}={price}{mul}0")

    @forall(
        name=sampled_from(("湯屋", "門票")),
        price=integers(100, 5000),
        bad_scheme=sampled_from(("http://example.com", "ftp://example.com", "example.com", "local/file.html")),
    )
    def test_parse_rejects_non_https_source(self, name, price, bad_scheme):
        """2026-11-14: @source must be an https:// URL."""
        with self.assertRaises(argparse.ArgumentTypeError):
            trip_cost.parse(f"{name}={price}@{bad_scheme}")

    @forall(hours=integers(1, 24))
    def test_minutes_hour_minute_equivalence(self, hours):
        """2026-11-19: hours and equivalent minutes must convert identically."""
        self.assertEqual(trip_cost.minutes(f"湯屋 {hours}小時"), float(hours * 60))
        self.assertEqual(trip_cost.minutes(f"湯屋 {hours} hr"), float(hours * 60))
        self.assertEqual(trip_cost.minutes(f"湯屋 {hours * 60}分鐘"), trip_cost.minutes(f"湯屋 {hours}小時"))

    @forall(
        perk=sampled_from(("免費停車", "免費 Wi-Fi", "免費wifi", "免費早餐", "免費接駁車", "免費提供毛巾")),
        room=sampled_from(("雙人房", "湯屋", "精緻套房")),
    )
    def test_free_regex_ignores_non_admission_perks(self, perk, room):
        """8cd8bce: free parking/Wi-Fi/breakfast must never satisfy admission-only FREE."""
        self.assertIsNone(trip_cost.FREE.search(f"{room}附設{perk}"))

    def test_shared_single_source_of_truth_invariants(self):
        """Dedup guard: trip-cost.py and places.py must share page_evidence.FREE pattern verbatim."""
        self.assertEqual(trip_cost.FREE.pattern, page_evidence.FREE.pattern)
        self.assertEqual(places.FREE.pattern, page_evidence.FREE.pattern)

    def test_read_preferences_fallback_and_validation(self):
        """hermes_sessions.read_preferences: profile fallback, corrupt-JSON fallback, and non-dict rejection."""
        hermes_sessions = _load("prop_hermes_sessions", SCRIPTS / "hermes_sessions.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            root_prefs = root / "shared" / "travel-workflow" / "preferences.json"
            root_prefs.parent.mkdir(parents=True, exist_ok=True)
            root_prefs.write_text('{"show_unconfirmed": false}', encoding="utf-8")

            # 1. Profile folder falls back two levels up to Hermes root
            profile = root / "profiles" / "trip"
            profile.mkdir(parents=True, exist_ok=True)
            self.assertEqual(hermes_sessions.read_preferences(profile), {"show_unconfirmed": False})

            # 2. Corrupt JSON in profile falls back to root preferences.json
            bad_profile_prefs = profile / "shared" / "travel-workflow" / "preferences.json"
            bad_profile_prefs.parent.mkdir(parents=True, exist_ok=True)
            bad_profile_prefs.write_text("{broken json", encoding="utf-8")
            self.assertEqual(hermes_sessions.read_preferences(profile), {"show_unconfirmed": False})

            # 3. Non-dict JSON returns None
            root_prefs.write_text("[1, 2, 3]", encoding="utf-8")
            self.assertIsNone(hermes_sessions.read_preferences(root))


# ---------------------------------------------------------------------------
# C. page_evidence.py: wrap-around months, URL-encoded text, phones, hidden HTML
# ---------------------------------------------------------------------------

class PageEvidencePropertyTests(unittest.TestCase):
    @forall(start_m=integers(1, 12), end_m=integers(1, 12))
    def test_in_months_wraparound_invariants(self, start_m, end_m):
        """2026-11-20: in_months handles both normal (5-9) and wrap-around (10-4) ranges consistently."""
        self.assertTrue(page_evidence.in_months(start_m, (start_m, end_m)))
        self.assertTrue(page_evidence.in_months(end_m, (start_m, end_m)))
        included = [m for m in range(1, 13) if page_evidence.in_months(m, (start_m, end_m))]
        expected_len = ((end_m - start_m) % 12) + 1
        self.assertEqual(len(included), expected_len)
        # Travel.py's copy must agree with page_evidence's copy on every (m, start, end)
        for m in range(1, 13):
            self.assertEqual(
                page_evidence.in_months(m, (start_m, end_m)),
                travel._in_month_range(m, start_m, end_m),
            )

    @forall(hidden_price=integers(100, 9999), visible_price=integers(100, 9999))
    def test_visible_strips_url_encoded_prices(self, hidden_price, visible_price):
        """2026-11-19: prices hidden inside URL-encoded share links are invisible; plain prices survive."""
        if hidden_price == visible_price:
            return
        encoded = quote(f"價格{hidden_price}起，平日2小時", safe="")
        raw = f"https://line.me/R/msg/text/?{encoded} 官網現場價 NT${visible_price}"
        cleaned = page_evidence.visible(raw)
        self.assertIsNone(page_evidence.price_pattern(hidden_price).search(cleaned))
        self.assertIsNotNone(page_evidence.price_pattern(visible_price).search(cleaned))

    @forall(
        area=sampled_from(("02", "03", "04", "07")),
        p1=integers(2000, 9999),
        p2=integers(1000, 9999),
        fax_p1=integers(2000, 9999),
        fax_p2=integers(1000, 9999),
    )
    def test_phones_on_page_skips_fax_and_deduplicates(self, area, p1, p2, fax_p1, fax_p2):
        """2026-11-20: fax numbers are excluded and duplicate phone numbers appear at most once."""
        phone = f"{area}-{p1}-{p2}"
        fax = f"{area}-{fax_p1}-{fax_p2}"
        if phone == fax:
            return
        body = f"電話：{phone}\n預約專線：({area}){p1}{p2}\n傳真：{fax}\nFAX: {fax}"
        found = page_evidence.phones_on_page(body)
        digits_list = [re.sub(r"\D", "", item) for item in found]
        self.assertEqual(len(digits_list), len(set(digits_list)))
        self.assertIn(f"{area}{p1}{p2}", digits_list)
        self.assertNotIn(f"{area}{fax_p1}{fax_p2}", digits_list)

    @forall(
        hidden_price=integers(200, 9000),
        shown_price=integers(200, 9000),
        hide_mode=sampled_from(("script", "style", "display_none", "hidden_attr")),
        examples=({"hidden_price": 300, "shown_price": 1300, "hide_mode": "script"},),
    )
    def test_read_page_never_leaks_hidden_prices(self, hidden_price, shown_price, hide_mode):
        """Hidden HTML elements (script/style/display:none/hidden) must never leak prices into visible_text."""
        if hidden_price == shown_price:
            return
        if hide_mode == "script":
            secret = f"<script>var p = 'NT${hidden_price}';</script>"
        elif hide_mode == "style":
            secret = f"<style>/* NT${hidden_price} */</style>"
        elif hide_mode == "display_none":
            secret = f"<div style='display: none'>NT${hidden_price}</div>"
        else:
            secret = f"<div hidden>NT${hidden_price}</div>"
        html_doc = f"<html><body>{secret}<p>雙人湯屋 NT${shown_price}</p></body></html>"
        vis = page_evidence.visible_text(html_doc)
        self.assertIsNotNone(page_evidence.price_pattern(shown_price).search(vis))
        self.assertIsNone(page_evidence.price_pattern(hidden_price).search(vis))


# ---------------------------------------------------------------------------
# D. booking-links.py & travel.py: URL cleaning, prefill, wrong-country guard
# ---------------------------------------------------------------------------

class OverseasUrlAndCountryPropertyTests(unittest.TestCase):
    @forall(
        adults=integers(1, 6),
        children=integers(1, 3),
        age1=integers(1, 17),
        age2=integers(1, 17),
        gclid=text("abcdefghijklmnopqrstuvwxyz0123456789", min_size=6, max_size=14),
        wrapped=booleans(),
    )
    def test_clean_booking_url_preserves_children_strips_tracking_and_is_idempotent(
        self, adults, children, age1, age2, gclid, wrapped
    ):
        """f2d0346 / 1ea0ff5: unwrap Google clk, strip tracking bloat, preserve children params, idempotent."""
        q = [
            ("dest_id", "-240905"),
            ("checkin", "2026-12-10"),
            ("checkout", "2026-12-14"),
            ("group_adults", str(adults)),
            ("group_children", str(children)),
            ("age", str(age1)),
            ("age", str(age2)),
            ("no_rooms", "1"),
            ("gclid", gclid),
            ("utm_source", "google_ads"),
            ("fbclid", "fb12345"),
            ("label", "huge_bloat_param_to_drop"),
        ]
        booking = "https://www.booking.com/searchresults.zh-tw.html?" + urlencode(q)
        raw = (
            "https://www.google.com/travel/lodging/clk?"
            + urlencode({"pc": "abc", "pcurl": booking})
            if wrapped
            else booking
        )
        cleaned = travel.clean_booking_url(raw)
        parts = urlsplit(cleaned)
        pairs = parse_qsl(parts.query)
        keys = {k.lower() for k, _ in pairs}

        self.assertNotIn("/travel/lodging/clk", parts.path)
        self.assertTrue(keys.isdisjoint(travel.TRACKING_QUERY_KEYS))
        self.assertNotIn("label", keys)
        self.assertIn(("group_children", str(children)), pairs)
        self.assertIn(("age", str(age1)), pairs)
        self.assertIn(("age", str(age2)), pairs)
        self.assertIn(("group_adults", str(adults)), pairs)
        # Idempotence
        self.assertEqual(travel.clean_booking_url(cleaned), cleaned)

    @forall(
        checkin=dates(dt.date(2026, 1, 1), dt.date(2027, 6, 1)),
        nights=integers(1, 14),
        guests=integers(1, 6),
        site=sampled_from(("booking", "agoda", "other")),
    )
    def test_prefill_booking_url_site_invariants(self, checkin, nights, guests, site):
        """booking-links.py: Booking/Agoda receive exact dates & guest counts; other domains stay untouched."""
        checkout = checkin + dt.timedelta(days=nights)
        if site == "booking":
            url = "https://www.booking.com/hotel/jp/sample.zh-tw.html?aid=123"
            out = booking_links.prefill_booking_url(url, checkin=checkin, checkout=checkout, guests=guests)
            q = dict(parse_qsl(urlsplit(out).query))
            self.assertEqual(q["checkin"], checkin.isoformat())
            self.assertEqual(q["checkout"], checkout.isoformat())
            self.assertEqual(q["group_adults"], str(guests))
            self.assertEqual(q["no_rooms"], "1")
        elif site == "agoda":
            url = "https://www.agoda.com/zh-tw/sample/hotel/osaka-jp.html"
            out = booking_links.prefill_booking_url(url, checkin=checkin, checkout=checkout, guests=guests)
            q = dict(parse_qsl(urlsplit(out).query))
            self.assertEqual(q["checkIn"], checkin.isoformat())
            self.assertEqual(q["los"], str(nights))
            self.assertEqual(q["adults"], str(guests))
            self.assertEqual(q["rooms"], "1")
        else:
            url = "https://www.example-ryokan.jp/rooms"
            out = booking_links.prefill_booking_url(url, checkin=checkin, checkout=checkout, guests=guests)
            self.assertEqual(out, url)

    @forall(
        jp_city=sampled_from(("東京", "大阪", "福岡", "沖繩", "京都", "札幌", "Tokyo", "Osaka", "Fukuoka")),
        signal=sampled_from(("tw_name", "tw_area", "booking_tw", "booking_twd", "agoda_twd", "google_ts_taipei")),
    )
    def test_wrong_country_rejects_taiwan_ip_fallback_for_japan(self, jp_city, signal):
        """84c9636 / 45e623e: Taiwan IP-fallback hotels must always be rejected for Japan destinations."""
        hotel = {
            "name": "Sample Hotel",
            "area": "Central",
            "booking_url": "https://www.booking.com/hotel/jp/ok.html?xfc=JPY",
            "google_url": "https://www.google.com/travel/hotels/entity/abc",
        }
        if signal == "tw_name":
            hotel["name"] = "西門町康定館旅店"
        elif signal == "tw_area":
            hotel["area"] = "台北市萬華區"
        elif signal == "booking_tw":
            hotel["booking_url"] = "https://www.booking.com/hotel/tw/fallback.html"
        elif signal == "booking_twd":
            hotel["booking_url"] = "https://www.booking.com/hotel/jp/fallback.html?xfc=TWD"
        elif signal == "agoda_twd":
            hotel["booking_url"] = "https://www.agoda.com/hotel.html?PartnerCurrency=TWD"
        else:
            ts = base64.urlsafe_b64encode(b"\x0a\x10Wanhua, Taipei, Taiwan").decode("ascii").rstrip("=")
            hotel["google_url"] = f"https://www.google.com/travel/hotels?ts={ts}"
        self.assertTrue(travel.is_wrong_country_overseas_hotel(jp_city, hotel))

    @forall(
        jp_city=sampled_from(("東京", "京都", "大阪", "福岡")),
        overlap=sampled_from(("台東區淺草飯店", "板橋區商務旅館", "高雄山溫泉旅館")),
    )
    def test_wrong_country_does_not_false_positive_on_japanese_wards(self, jp_city, overlap):
        """45e623e: Japanese wards overlapping TW place names (台東區/板橋區/高雄) must not be falsely rejected."""
        hotel = {
            "name": overlap,
            "area": "台東區",
            "booking_url": "https://www.booking.com/hotel/jp/valid.html?xfc=JPY",
            "google_url": "https://www.google.com/travel/hotels/entity/valid",
        }
        self.assertFalse(travel.is_wrong_country_overseas_hotel(jp_city, hotel))


# ---------------------------------------------------------------------------
# E. travel.py: gift-value filter, 600 floor, seasons, budgets, comparisons, SQL
# ---------------------------------------------------------------------------

class TravelLocalAndComparePropertyTests(unittest.TestCase):
    @forall(
        room_price=integers(600, 25000),
        gift_price=integers(100, 5000),
        room_fmt=sampled_from(("NT${p}", "${p}", "{p}元", "NTD {p}", "{p} TWD")),
        gift_word=sampled_from(("市值", "價值")),
        gift_fmt=sampled_from(("NT${g}", "${g}", "{g}元", "NTD {g}")),
    )
    def test_gift_value_strip_preserves_room_price_and_drops_gift(self, room_price, gift_price, room_fmt, gift_word, gift_fmt):
        """508701b / 4bb34f8 / 3de1dd6 / f9b9e70: gift value is stripped inline without eating room price (even in 元)."""
        if room_price == gift_price:
            return
        r_str = room_fmt.format(p=f"{room_price:,}")
        g_str = gift_fmt.format(g=f"{gift_price:,}")
        line = f"雅緻雙人房 {r_str}（贈{gift_word}{g_str}沐浴組）"
        extracted = travel._extract_prices_from_line(line)
        self.assertIn(room_price, extracted, f"room_price lost in {line!r} -> {extracted}")
        self.assertNotIn(gift_price, extracted, f"gift_price leaked in {line!r} -> {extracted}")

    @forall(
        low_price=integers(50, 599),
        high_price=integers(600, 15000),
        guests=integers(1, 4),
        nights=integers(1, 4),
    )
    def test_select_best_price_line_overnight_600_floor_and_no_bathhouse(self, low_price, high_price, guests, nights):
        """8ff7e44 / 9b67f85: overnight stays never pick <NT$600 noise or bathhouse/hourly lines."""
        lines_only_bad = [
            f"雙人房加棉被 NT${low_price}",
            f"精緻雙人房優惠折抵 NT${low_price}",
            f"景觀湯屋 60分鐘 NT${high_price}",
        ]
        self.assertIsNone(
            travel.select_best_price_line(lines_only_bad, nights=nights, guests=guests, is_weekend=True)
        )
        lines_with_good = lines_only_bad + [f"雅緻雙人房 假日 NT${high_price}"]
        res = travel.select_best_price_line(lines_with_good, nights=nights, guests=guests, is_weekend=True)
        self.assertIsNotNone(res)
        _, unit, qty = res
        self.assertEqual(unit, high_price)
        self.assertGreaterEqual(unit, 600)
        self.assertGreaterEqual(qty, nights)

    @forall(
        baodong_price=integers(800, 2000),
        room_price=integers(2200, 6000),
        guests=integers(1, 4),
    )
    def test_select_best_price_line_skips_large_group_baodong_for_small_party(self, baodong_price, room_price, guests):
        """2026-12-04: 2-person stay must never pick a 12-person 包棟 line over a real room."""
        lines = [
            f"12人包棟 / 房型及房價 NT${baodong_price}",
            f"標準雙人房 NT${room_price}",
        ]
        res = travel.select_best_price_line(lines, nights=1, guests=guests, is_weekend=True)
        self.assertIsNotNone(res)
        self.assertEqual(res[1], room_price)
        self.assertNotIn("包棟", res[0])
        # Range like 4-6人 must still be selectable for guests=4
        range_res = travel.select_best_price_line(["溫馨家庭房 4-6人 NT$3,600"], nights=1, guests=4, is_weekend=True)
        self.assertIsNotNone(range_res)
        self.assertEqual(range_res[1], 3600)

    def test_north_taiwan_area_priority_and_uukt_blocked(self):
        """2026-12-04: short weekend trips from Northern Taiwan distinguish North vs South; uukt.com.tw is blocked."""
        for north in ("北投", "礁溪", "烏來", "淡水", "新北板橋", "金山", "萬里", "冬山", "桃園"):
            self.assertTrue(travel._is_north_taiwan_area(north), north)
        for south in ("屏東恆春", "雲林古坑", "台南安平", "嘉義阿里山", "高雄", "南投信義", "台中大安"):
            self.assertFalse(travel._is_north_taiwan_area(south), south)
        self.assertFalse(places.is_official_venue_url("https://uukt.com.tw/kenting/60", "古皮公寓"))

    @forall(
        month=integers(1, 12),
        p1=integers(800, 4000),
        p2=integers(800, 4000),
        pair=sampled_from((("旺季", "淡季"), ("冬季", "夏季"))),
    )
    def test_select_best_price_line_never_guesses_undated_seasons(self, month, p1, p2, pair):
        """b537dee / 33ceb58: when undated peak/off-peak lines coexist, never guess which season applies."""
        a, b = pair
        lines = [f"雙人房 {a} NT${p1}", f"雙人房 {b} NT${p2}"]
        self.assertIsNone(travel.select_best_price_line(lines, nights=1, guests=2, month=month))

    @forall(
        trip_date=dates(dt.date(2026, 3, 1), dt.date(2027, 12, 1)),
        days_ago=integers(1, 180),
        promo_price=integers(800, 3000),
        regular_price=integers(3100, 8000),
    )
    def test_select_best_price_line_ignores_expired_promos(self, trip_date, days_ago, promo_price, regular_price):
        """Expired date-range promos (end < trip_date) must never beat valid regular rates."""
        end_d = trip_date - dt.timedelta(days=days_ago)
        start_d = end_d - dt.timedelta(days=10)
        promo = f"雙人房 {start_d.year}/{start_d.month}/{start_d.day}~{end_d.year}/{end_d.month}/{end_d.day} NT${promo_price}"
        regular = f"標準雙人房 NT${regular_price}"
        res = travel.select_best_price_line([promo, regular], nights=1, guests=2, trip_date=trip_date)
        self.assertIsNotNone(res)
        self.assertEqual(res[1], regular_price)

    @forall(
        amount=integers(1000, 100000),
        foreign=sampled_from(("日圓", "日幣", "JPY", "USD", "美金", "歐元", "KRW", "HKD")),
    )
    def test_owner_quoted_budget_rejects_foreign_currency_and_non_entire_trip(self, amount, foreign):
        """3b2117d: foreign-currency quotes or non-entire_trip scopes must return None."""
        self.assertIsNone(travel.owner_quoted_budget({"budget": {"amount": amount, "quote": f"預算 {amount} {foreign}"}}))
        self.assertIsNone(travel.owner_quoted_budget({"budget": {"amount": amount, "quote": f"{amount}", "currency": "JPY"}}))
        self.assertIsNone(travel.owner_quoted_budget({"budget": {"amount": amount, "quote": f"{amount}", "scope": "per_person"}}))
        self.assertEqual(
            travel.owner_quoted_budget({"budget": {"amount": amount, "quote": f"整趟預算 {amount} 元"}}),
            amount,
        )

    @forall(
        prices=lists(integers(15000, 60000), min_size=2, max_size=4),
        unconfirmed_count=integers(0, 2),
    )
    def test_format_compare_line_uses_nt_diff_no_percent_and_keeps_unconfirmed(self, prices, unconfirmed_count):
        """fc6817e / 352f95e: comparison footer uses NT$ diffs (never %), and always lists unconfirmed cities."""
        names = ["福岡", "大阪", "沖繩", "東京", "札幌", "名古屋"]
        rows = [(names[i], p, {}) for i, p in enumerate(prices)]
        rows.sort(key=lambda r: r[1])
        unconf_names = [names[len(prices) + j] for j in range(unconfirmed_count)]
        rows += [(c, None, {}) for c in unconf_names]

        line = travel.format_compare_line(rows)
        self.assertNotIn("%", line)
        min_p = rows[0][1]
        self.assertIn(travel_money.money(min_p), line)
        for city, price, _ in rows[1:]:
            if price is None:
                self.assertIn(city, line)
                self.assertIn("未確認", line)
            else:
                diff = price - min_p
                if diff == 0:
                    self.assertIn(f"{city} 同價", line)
                else:
                    self.assertIn(f"{city} 貴 {travel_money.money(diff)}", line)

    @forall(
        near_price=integers(8000, 20000),
        far_cheaper_price=integers(3000, 7999),
        other_price=integers(8000, 25000),
        delta_near=integers(-14, 14),
        delta_far=integers(15, 90),
    )
    def test_query_japan_sql_rankings_prefers_near_dates_and_sorts(
        self, near_price, far_cheaper_price, other_price, delta_near, delta_far
    ):
        """72c1c0e / 47abcc2: SQL ranking prefers ±14d matching tripLength over cheaper distant dates, sorted ascending."""
        today = dt.date.today()
        target = today + dt.timedelta(days=60)
        near_ob = (target + dt.timedelta(days=delta_near)).isoformat()
        far_ob = (target + dt.timedelta(days=delta_far)).isoformat()
        self.assertGreater(far_ob, today.isoformat(), f"far_ob must be in the future (target={target.isoformat()})")
        now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "trip-bot.db"
            con = sqlite3.connect(str(db_path))
            try:
                con.executescript(
                    """
                    CREATE TABLE watches (id INTEGER PRIMARY KEY, regionLabel TEXT, active INTEGER, tripLength TEXT);
                    CREATE TABLE observations (id INTEGER PRIMARY KEY, watchId INTEGER, city TEXT, price REAL, stops INTEGER, scannedAt TEXT, outboundDate TEXT);
                    """
                )
                con.execute("INSERT INTO watches VALUES (1, '日本', 1, 'weekend')")
                con.execute("INSERT INTO observations VALUES (1, 1, 'Fukuoka', ?, 0, ?, ?)", (far_cheaper_price, now_iso, far_ob))
                con.execute("INSERT INTO observations VALUES (2, 1, 'Fukuoka', ?, 0, ?, ?)", (near_price, now_iso, near_ob))
                con.execute("INSERT INTO observations VALUES (3, 1, 'Osaka', ?, 0, ?, ?)", (other_price, now_iso, near_ob))
                con.commit()
            finally:
                con.close()
            total, ranked = travel.query_japan_sql_rankings(db_path, nights=3, outbound=target.isoformat())
            ctx_msg = f"target={target.isoformat()}, near_ob={near_ob}, far_ob={far_ob}"
            self.assertEqual(total, 2, ctx_msg)
            by_city = {en: price for en, _, price in ranked}
            self.assertEqual(by_city["Fukuoka"], near_price, ctx_msg)
            self.assertEqual(by_city["Osaka"], other_price, ctx_msg)
            self.assertEqual([r[2] for r in ranked], sorted(r[2] for r in ranked), ctx_msg)


# ---------------------------------------------------------------------------
# F. places.py & format-plan.py: kinds, dedup, phone anchor, gov portals, area
# ---------------------------------------------------------------------------

class PlacesAndDedupPropertyTests(unittest.TestCase):
    @forall(kind=sampled_from(places.KINDS))
    def test_kind_problem_accepts_valid_and_rejects_empty_when_required(self, kind):
        """df42fc0: valid kinds pass; required=True rejects empty string and unknown kinds."""
        self.assertIsNone(places.kind_problem(kind, required=True))
        self.assertIsNone(places.kind_problem(kind, required=False))
        self.assertIsNotNone(places.kind_problem("", required=True))
        self.assertIsNotNone(places.kind_problem(None, required=True))
        self.assertIsNotNone(places.kind_problem("無效類型", required=True))

    @forall(
        use_trad_feng=booleans(),
        use_trad_tai=booleans(),
        upper_en=booleans(),
    )
    def test_name_matches_normalizes_feng_tai_and_case(self, use_trad_feng, use_trad_tai, upper_en):
        """4bb34f8 / 508701b: 豐/丰, 臺/台, and ASCII case normalize identically in _name_matches."""
        place = {"name": "北投晶泉丰旅 Wellspring", "area": "台北北投"}
        q_feng = "豐" if use_trad_feng else "丰"
        q_tai = "臺" if use_trad_tai else "台"
        q_en = "WELLSPRING" if upper_en else "wellspring"
        self.assertTrue(places._name_matches(place, f"{q_tai}北 晶泉{q_feng}旅 {q_en}"))

    @forall(
        phone=sampled_from(("02-2891-1118", "03-910-2000", "0800-000-123")),
        area_a=sampled_from(("北投", "烏來", "金山")),
        area_b=sampled_from(("礁溪", "淡水", "南投魚池")),
    )
    def test_same_place_chain_branches_and_symmetry(self, phone, area_a, area_b):
        """508701b / 4bb34f8: distinct chain branches sharing a central phone must not collide; same_place is symmetric."""
        branch_a = format_plan.place_identity(f"{area_a}晶泉飯店", f"https://{area_a}.chain.com.tw/rooms", phone, area_a)
        branch_b = format_plan.place_identity(f"{area_b}晶泉旅宿", f"https://{area_b}.chain.com.tw/rooms", phone, area_b)
        self.assertFalse(format_plan.same_place(branch_a, branch_b))
        self.assertEqual(format_plan.same_place(branch_a, branch_b), format_plan.same_place(branch_b, branch_a))

        # Same area + different hosts + distinct names -> still separate
        diff_host = format_plan.place_identity("甲館溫泉", "https://hotel-a.com.tw/", phone, area_a)
        diff_host2 = format_plan.place_identity("乙館行館", "https://hotel-b.com.tw/", phone, area_a)
        self.assertFalse(format_plan.same_place(diff_host, diff_host2))

        # Same URL -> always same_place
        same_url = format_plan.place_identity("別名分頁", f"https://{area_a}.chain.com.tw/rooms", "", area_b)
        self.assertTrue(format_plan.same_place(branch_a, same_url))
        self.assertTrue(format_plan.same_place(same_url, branch_a))

    @forall(
        mid=sampled_from(("04", "05", "06", "07", "08", "037", "049", "089")),
        tail=integers(1000, 9999),
        north_prefix=sampled_from(("02-", "(02)", "03-9", "03-3")),
        off_prefix=sampled_from(("04-", "(04)", "05-", "06-", "07-", "037-", "049-", "089-", "08-7", "03-8")),
        toll_free=sampled_from(("0800-", "(0800)", "0809-")),
    )
    def test_has_off_north_phone_anchored_at_start(self, mid, tail, north_prefix, off_prefix, toll_free):
        """4711de2: only phones STARTING with off-north area codes trigger; middle digits & 0800/0809 never do."""
        self.assertFalse(places._has_off_north_phone([f"{toll_free}{mid}{tail}"]))
        self.assertFalse(places._has_off_north_phone([f"{north_prefix}{mid}{tail}"]))
        self.assertTrue(places._has_off_north_phone([f"{off_prefix}{tail}"]))

    @forall(
        prefix=sampled_from(("tour", "travel", "tourism")),
        city=sampled_from(("klcg", "tainan", "taichung", "nantou", "hsinchu")),
        gov_venue=sampled_from(("npm.gov.tw", "ntm.gov.tw", "forest.gov.tw")),
        blocked=sampled_from(places.DISCOVER_BLOCKED_HOSTS),
    )
    def test_is_official_venue_url_gov_portals_vs_venues_and_blocklist(self, prefix, city, gov_venue, blocked):
        """acdb707 / 4711de2: block gov portals & blocked hosts, allow standalone .gov.tw venues."""
        self.assertFalse(places.is_official_venue_url(f"https://{prefix}.{city}.gov.tw/spot/1", "某景點"))
        self.assertFalse(places.is_official_venue_url(f"https://www.{city}.gov.tw/news/1", f"{city}市政府最新公告"))
        self.assertTrue(places.is_official_venue_url(f"https://www.{gov_venue}/visit/tickets", "國立台灣場館 票價資訊"))
        self.assertFalse(places.is_official_venue_url(f"https://{blocked}/hotel/123", "某溫泉飯店"))
        self.assertFalse(places.is_official_venue_url(f"https://sub.{blocked}/hotel/123", "某溫泉飯店"))

    @forall(
        low=integers(10, 599),
        high=integers(600, 12000),
        noise=sampled_from(("加人", "加床", "清潔費", "押金", "停車", "罰鍰", "折抵", "免運", "購物車")),
    )
    def test_filter_opendata_hotel_price_lines_floor_and_noise(self, low, high, noise):
        """8ff7e44 / 9b67f85: opendata_hotel keeps only >=600 non-noise rate lines."""
        lines = [
            f"雙人房 NT${low}",
            f"雙人房 {noise} NT${high}",
            f"雙人房 假日 NT${high}",
        ]
        kept = places.filter_opendata_price_lines("opendata_hotel", lines)
        self.assertEqual(kept, [f"雙人房 假日 NT${high}"])

    @forall(
        target_area=sampled_from(("南投鹿谷", "南投魚池", "台中和平", "苗栗泰安", "台南白河", "嘉義阿里山", "屏東恆春")),
        wrong_county=sampled_from(("台北市大安區", "新北市板橋區", "花蓮縣吉安鄉", "宜蘭縣礁溪鄉")),
    )
    def test_verify_discovered_area_central_south_consistency(self, target_area, wrong_county):
        """8cae5b0 / ad2841f: central/south discover requires unambiguous match and rejects conflicting addresses."""
        # Conflicting address must return None even if title looks plausible
        self.assertIsNone(
            places._verify_discovered_area("山林會館", f"{target_area}山林會館", f"地址：{wrong_county}中正路1號", [], target_area)
        )
        # Missing any target token in both title and address must return None
        self.assertIsNone(
            places._verify_discovered_area("神秘民宿", "神秘民宿官網", "歡迎蒞臨本館", [], target_area)
        )


# ---------------------------------------------------------------------------
# G. phone-check.py & travel-reply-check plugin
# ---------------------------------------------------------------------------

class PhoneCheckAndReplyPluginPropertyTests(unittest.TestCase):
    @forall(
        start=dates(dt.date(2026, 1, 1), dt.date(2026, 12, 20)),
        nights=integers(1, 6),
        wrong_delta=sampled_from((-1, 1, 2)),
    )
    def test_days_problems_detects_mismatches_and_accepts_matches(self, start, nights, wrong_delta):
        """2026-11-25: matching date range + N天M夜 passes; mismatched days or nights flags days_mismatch."""
        end = start + dt.timedelta(days=nights)
        span = f"{start.month}/{start.day}–{end.month}/{end.day}"
        good = f"{span} {nights + 1}天{nights}夜 福岡 2人"
        self.assertEqual(phone_check.days_problems(good), [])

        bad_nights = max(0, min(6, nights + wrong_delta))
        if bad_nights != nights:
            bad = f"{span} {bad_nights + 1}天{bad_nights}夜 福岡 2人"
            probs = phone_check.days_problems(bad)
            self.assertTrue(any(p["kind"] == "days_mismatch" for p in probs), f"missed mismatch in {bad!r}")

    @forall(
        host=sampled_from(("example.com", "skyscanner.com", "expedia.com")),
        slug=text("abcdefghijklmnopqrstuvwxyz", min_size=3, max_size=8),
    )
    def test_link_kind_word_boundaries_and_precedence(self, host, slug):
        """e363c3c / 2f15bdc / 55a7ae9: URL path beats brand; whole-word ASCII prevents dinner/finnair/hana traps."""
        self.assertEqual(phone_check.link_kind(f"https://{host}/flights/{slug}"), "機票")
        self.assertEqual(phone_check.link_kind(f"https://{host}/hotels/{slug}"), "住宿")
        self.assertEqual(phone_check.link_kind(f"https://www.finnair.com/{slug}", "Finnair"), "機票")
        self.assertIsNone(phone_check.link_kind(f"https://www.example.com/{slug}", "best dinner spot"))
        self.assertEqual(phone_check.link_kind("https://www.hotel-hana.co.jp/rooms", "花旅館"), "住宿")
        self.assertEqual(phone_check.link_kind("https://travel.rakuten.co.jp/hotel/1"), "住宿")
        self.assertIsNone(phone_check.link_kind("https://www.rakuten.co.jp/shop/abc", "樂天市場"))

    @forall(
        hour=integers(0, 23),
        minute=integers(0, 59),
        stay_word=sampled_from(("住宿", "飯店", "入住", "退房")),
    )
    def test_flight_time_and_leg_heading_invariants(self, hour, minute, stay_word):
        """2026-11-25 / 3ed6613 / 55a7ae9: CJK-adjacent times normalize to HH:MM; stay headings aren't flight legs."""
        text_line = f"去程{hour}:{minute:02d}起飛"
        self.assertEqual(phone_check.times_in(text_line), {f"{hour:02d}:{minute:02d}"})
        self.assertIsNone(phone_check.leg_heading(f"### 去程當晚{stay_word}"))
        self.assertIsNone(phone_check.leg_heading("### 去程與回程總覽"))
        self.assertEqual(phone_check.leg_heading("### 去程航班"), "去程")

    @forall(
        slashes=integers(0, 6),
        quote_ch=sampled_from(('"', "'")),
        subcmd=sampled_from(("local", "overseas", "detail")),
        other_subcmd=sampled_from(("prices", "photo", "check", "schedule", "remind")),
    )
    def test_travel_plan_subcmd_arbitrary_backslash_escaping(self, slashes, quote_ch, subcmd, other_subcmd):
        """c5ce82f / 7c4bc03: TRAVEL_PLAN_SUBCMD matches arbitrary backslash-escaped quotes before local/overseas/detail."""
        esc = "\\" * slashes + quote_ch
        good = f'python "C:/scripts/travel.py{esc} {subcmd} --area 礁溪'
        bad = f'python "C:/scripts/travel.py{esc} {other_subcmd} --area 礁溪'
        self.assertIsNotNone(reply_check.TRAVEL_PLAN_SUBCMD.search(good), f"missed {good!r}")
        self.assertIsNone(reply_check.TRAVEL_PLAN_SUBCMD.search(bad), f"false match on {bad!r}")

    @forall(
        bullet=sampled_from(("•", "・", "-", "*")),
        hour=integers(0, 23),
        minute=integers(0, 59),
        price=integers(100, 9999),
        day_n=integers(1, 7),
    )
    def test_bullet_entry_colon_time_link_and_punctuation_invariants(self, bullet, hour, minute, price, day_n):
        """480f8d8 / 8154d43 / 6098cef / 9a3d203: names with spaces/one-sided digit colons match; times/links/sentences don't."""
        self.assertIsNotNone(reply_check.BULLET_ENTRY.match(f"{bullet} Dormy Inn 淺草：NT${price}"))
        self.assertIsNotNone(reply_check.BULLET_ENTRY.match(f"{bullet} Day {day_n}: NT${price}"))
        self.assertIsNotNone(reply_check.BULLET_ENTRY.match(f"{bullet} 門票:{price}元"))
        # Negative controls: times, links, and punctuation before colon
        self.assertIsNone(reply_check.BULLET_ENTRY.match(f"{bullet} {hour:02d}:{minute:02d} 入住"))
        self.assertIsNone(reply_check.BULLET_ENTRY.match(f"{bullet} https://example.com/price"))
        self.assertIsNone(reply_check.BULLET_ENTRY.match(f"{bullet} 這間很讚，價格：NT${price}"))

    @forall(
        src_a=text("abcdefghijklmnopqrstuvwxyz0123456789", min_size=4, max_size=10),
        src_b=text("abcdefghijklmnopqrstuvwxyz0123456789", min_size=4, max_size=10),
        date_a=dates(dt.date(2026, 1, 1), dt.date(2026, 12, 31)),
    )
    def test_lost_provenance_guards_existing_sources(self, src_a, src_b, date_a):
        """2026-11-14: appending new records loses no provenance; modifying/removing existing source/queried_at is caught."""
        if src_a == src_b:
            return
        before = json.dumps([{"source": f"https://{src_a}.tw", "queried_at": date_a.isoformat()}])
        appended = json.dumps([
            {"source": f"https://{src_a}.tw", "queried_at": date_a.isoformat()},
            {"source": f"https://{src_b}.tw", "queried_at": date_a.isoformat()},
        ])
        rewritten = json.dumps([{"source": f"https://{src_b}.tw", "queried_at": date_a.isoformat()}])
        self.assertEqual(reply_check.lost_provenance(before, appended), [])
        self.assertTrue(len(reply_check.lost_provenance(before, rewritten)) >= 1)

    @forall(
        flight_total=integers(10000, 40000),
        hotel_total=integers(5000, 30000),
        unit_unconf=integers(30, 500),
    )
    def test_corrected_costs_keeps_overseas_lines_and_marks_once(self, flight_total, hotel_total, unit_unconf):
        """f2d0346 / 1ea0ff5 / 2026-11-19: never drop overseas ✈️/🏨 lines; mark unconfirmed compound amounts only once."""
        grand = flight_total + hotel_total
        tool_out = f"總計 NT${grand:,}\n• 雙人房 NT${hotel_total:,}"
        reply = (
            f"總計 NT${grand:,}\n"
            f"✈️ 虎航 2人 NT${flight_total:,}\n"
            f"🏨 ① 博多飯店 NT${hotel_total:,}"
        )
        fixed = reply_check.corrected_costs(reply, [tool_out])
        self.assertIn(f"✈️ 虎航 2人 NT${flight_total:,}", fixed)
        self.assertIn(f"🏨 ① 博多飯店 NT${hotel_total:,}", fixed)

        # Single-pass marking on compound amount NT$(2*u)（NT$u×2）in prose below the cost block
        pair_total = unit_unconf * 2
        local_out = f"總計 NT${pair_total:,}（全部未確認）\n• 餐費 NT${pair_total:,}（NT${unit_unconf:,}×2），未確認"
        local_reply = f"總計 NT${pair_total:,}\n\n說明：餐費約 NT${pair_total:,}（NT${unit_unconf:,}×2）"
        fixed_local = reply_check.corrected_costs(local_reply, [local_out])
        note_line = [ln for ln in fixed_local.splitlines() if ln.startswith("說明：")][0]
        self.assertEqual(note_line.count("（未確認）"), 1, f"double-marked: {note_line!r}")


class PropEngineSelfTests(unittest.TestCase):
    def test_forall_falsifies_and_shrinks_counterexample(self):
        @forall(trials=80, seed=42, x=integers(0, 1000))
        def broken_prop(case, x):
            case.assertLess(x, 10)

        with self.assertRaises(AssertionError) as ctx:
            broken_prop(self)
        msg = str(ctx.exception)
        self.assertIn("seed=42", msg)
        self.assertIn("{'x': 10}", msg)

    def test_forall_reports_seed_and_shrinks_non_assertion_exceptions(self):
        @forall(trials=80, seed=7, x=integers(0, 500))
        def crashing_prop(case, x):
            if x >= 5:
                raise KeyError(f"missing {x}")

        with self.assertRaises(AssertionError) as ctx:
            crashing_prop(self)
        msg = str(ctx.exception)
        self.assertIn("seed=7", msg)
        self.assertIn("{'x': 5}", msg)
        self.assertIn("KeyError", msg)

    def test_forall_deterministic_seed_reproducibility(self):
        seen_a, seen_b = [], []

        @forall(trials=25, seed=12345, n=integers(0, 10_000), flag=booleans())
        def rec_a(case, n, flag):
            seen_a.append((n, flag))

        @forall(trials=25, seed=12345, n=integers(0, 10_000), flag=booleans())
        def rec_b(case, n, flag):
            seen_b.append((n, flag))

        rec_a(self)
        rec_b(self)
        expected_trials = int(os.environ.get("PROP_TRIALS", "25"))
        self.assertEqual(len(seen_a), expected_trials)
        self.assertEqual(seen_a, seen_b)

    def test_forall_propagates_skip_test(self):
        @forall(trials=10, seed=99, x=integers(0, 10))
        def skipping_prop(case, x):
            case.skipTest("not applicable")

        with self.assertRaises(unittest.SkipTest):
            skipping_prop(self)

    def test_forall_shrink_ignores_skipped_candidates(self):
        @forall(trials=80, seed=1, x=integers(0, 200))
        def prop_with_skip_in_shrink(case, x):
            if x == 0:
                case.skipTest("ignore zero during shrink")
            case.assertLess(x, 10)

        with self.assertRaises(AssertionError) as ctx:
            prop_with_skip_in_shrink(self)
        self.assertIn("{'x': 10}", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
