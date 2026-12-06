#!/usr/bin/env python3
"""Unified deterministic travel engine for the Hermes travel workflow.

One entry point for all travel operations so AI roles stay small and never hand-stitch
prices, flight times, room types, or clickable booking links:

  travel.py overseas <城市> <出發 YYYY-MM-DD> <回程 YYYY-MM-DD> [--guests 2] [--budget 45000]
  travel.py local [--area 礁溪] [--kind 溫泉] [--date YYYY-MM-DD] [--nights 0] [--guests 2] [--budget 2000]
  travel.py detail <format-plan.py flags...>
  travel.py add-place <places.py add flags...>
  travel.py photo <place-photo.py flags...>
  travel.py prices <page-prices.py flags...>
  travel.py schedule --from <YYYY-MM-DD> --to <YYYY-MM-DD>
  travel.py remind <trip-reminders.py flags...>
  travel.py check <phone-check.py flags...>
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent


_MOD_CACHE = {}


def load_module(name, filename):
    mod = _MOD_CACHE.get(filename)
    if mod is not None:
        return mod
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    path = HERE / filename
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _MOD_CACHE[filename] = module
    return module


def default_hermes_root():
    # Installed under <root>/shared/travel-workflow/travel.py: HERE is authoritative
    # because Hermes sets HERMES_HOME to <root>/profiles/<profile> inside a profile's terminal.
    if HERE.name == "travel-workflow" and HERE.parent.name == "shared":
        return HERE.parent.parent
    if os.environ.get("HERMES_HOME"):
        home = Path(os.environ["HERMES_HOME"])
        if home.parent.name == "profiles":
            return home.parent.parent
        return home
    local = os.environ.get("LOCALAPPDATA")
    if local and (Path(local) / "hermes").is_dir():
        return Path(local) / "hermes"
    return HERE.parent.parent


def read_json_safe(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


_MONEY = load_module("travel_money", "travel_money.py")


def money(value):
    return _MONEY.money(int(round(value)))


def parse_amount(text):
    found = _MONEY.amounts(text or "")
    return int(re.sub(r"\D", "", found[0])) if found else None


def short_date(iso_date):
    try:
        d = dt.date.fromisoformat(iso_date)
        return f"{d.month:02d}/{d.day:02d}"
    except ValueError:
        return iso_date


def nights_between(start_iso, end_iso):
    d1 = dt.date.fromisoformat(start_iso)
    d2 = dt.date.fromisoformat(end_iso)
    return (d2 - d1).days


def next_saturday(today=None):
    base = today or dt.date.today()
    offset = (5 - base.weekday()) % 7
    if offset == 0:
        offset = 7
    return (base + dt.timedelta(days=offset)).isoformat()


def check_calendar_conflict(start_iso, end_iso, hermes_root):
    """Best-effort calendar conflict summary; returns None when free or unavailable."""
    cal_script = HERE / "calendar-check.py"
    if not cal_script.is_file():
        return None
    cal_file = Path(hermes_root) / "shared" / "annual-schedule" / "calendar.json"
    if not cal_file.is_file():
        return None
    try:
        res = subprocess.run(
            [sys.executable, str(cal_script), "--from", start_iso, "--to", end_iso,
             "--calendar", str(cal_file)],
            capture_output=True, text=True, encoding="utf-8", timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    out = (res.stdout or "").strip()
    if not out:
        return None
    first = out.splitlines()[0].strip()
    if "沒有排定的事" in first:
        return None
    # Keep only actual event lines (drop redundant header "12/6–12/6 行事曆：" and "未知：...")
    events = []
    for ln in out.splitlines():
        s = ln.strip()
        if not s or s.startswith("未知") or s.endswith("行事曆："):
            continue
        events.append(s.lstrip("•・-* ").strip())
    if not events:
        return None
    joined = "；".join(events[:2])
    return (joined[:22] + "…") if len(joined) > 23 else joined


# ---------------------------------------------------------------------------
# Overseas: scanner runner + deterministic parser + phone-ready card renderer
# ---------------------------------------------------------------------------

def resolve_scanner_cmd(hermes_root):
    """Return command prefix list to run scanner CLI (`... cli.ts`)."""
    root = Path(hermes_root)
    # 1. Live trip-bot project (preferred on the user's running Hermes home)
    trip_bot = root / "profiles" / "trip" / "projects" / "trip-bot"
    node_exe = shutil.which("node") or (
        r"C:\Program Files\nodejs\node.exe" if Path(r"C:\Program Files\nodejs\node.exe").is_file() else None
    )
    for candidate in (trip_bot,):
        tsx = candidate / "node_modules" / "tsx" / "dist" / "cli.mjs"
        cli = candidate / "src" / "cli.ts"
        if node_exe and tsx.is_file() and cli.is_file():
            return [node_exe, "--disable-warning=ExperimentalWarning", str(tsx), str(cli)], candidate

    # 2. runtime.json installed by setup.py
    runtime = read_json_safe(root / "shared" / "travel-workflow" / "runtime.json")
    if runtime.get("scanner_dir") and runtime.get("node"):
        sdir = Path(runtime["scanner_dir"])
        tsx = sdir / "node_modules" / "tsx" / "dist" / "cli.mjs"
        cli = sdir / "src" / "cli.ts"
        if Path(runtime["node"]).is_file() and tsx.is_file() and cli.is_file():
            return [runtime["node"], "--disable-warning=ExperimentalWarning", str(tsx), str(cli)], sdir

    # 3. Repo checkout sibling `scanner/`
    repo_scanner = REPO_ROOT / "scanner"
    tsx = repo_scanner / "node_modules" / "tsx" / "dist" / "cli.mjs"
    cli = repo_scanner / "src" / "cli.ts"
    if node_exe and tsx.is_file() and cli.is_file():
        return [node_exe, "--disable-warning=ExperimentalWarning", str(tsx), str(cli)], repo_scanner

    return None, None


MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
HOTEL_START_RE = re.compile(r"^(\d+)\.\s+\[([^\]]+)\]\((https?://[^)\s]+)\)\s*$")


def parse_deals_plan(raw_text, city, outbound_date, return_date, guests):
    """Deterministically parse `deals plan` stdout into structured flight + hotel data."""
    text = (raw_text or "").replace("\r\n", "\n")
    # Strip PLAN_TOTAL_NOTE footer first so its instructions ("寫「這次沒讀到訂票頁」", "有「＋托運行李」那行")
    # never falsely trigger no_booking_page or overwrite bag_estimate_per_person!
    text = text.split("「含機票」總價＝", 1)[0]
    nights = max(1, nights_between(outbound_date, return_date))
    data = {
        "city": city,
        "outbound_date": outbound_date,
        "return_date": return_date,
        "nights": nights,
        "guests": guests,
        "status": "ok",
        "reason": None,
        "flight": {
            "outbound_text": None,
            "inbound_text": None,
            "outbound_url": None,
            "inbound_url": None,
            "separate_tickets": False,
            "per_person": None,
            "bag_estimate_per_person": None,
            "baggage_status": "unknown",  # included | estimated | excluded | unknown
            "all_flights_url": None,
            "market": None,
        },
        "hotels": [],
        "all_hotels_url": None,
    }

    if "Google 暫時限流" in text:
        data["status"] = "rate_limited"
        data["reason"] = "Google 暫時限流"
        return data
    if "這次沒讀到航班" in text:
        data["status"] = "no_flights"
        data["reason"] = "這次沒讀到航班"
        return data

    lines = [ln.strip() for ln in text.splitlines()]
    fl = data["flight"]
    no_booking_page = ("這次沒讀到訂票頁" in text) or ("沒有符合時段的航班" in text)

    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln:
            i += 1
            continue

        # Hotel entry starts here
        hm = HOTEL_START_RE.match(ln)
        if hm:
            hotel = {
                "rank": int(hm.group(1)),
                "name": hm.group(2).strip(),
                "google_url": hm.group(3).strip(),
                "rating": None,
                "room_type": None,
                "room_confirmed": False,
                "public_bath": False,
                "area": None,
                "nightly": None,
                "site_name": None,
                "booking_url": hm.group(3).strip(),
                "stay_total": None,
                "combined_total": None,
                "per_person_total": None,
            }
            j = i + 1
            while j < len(lines):
                sub = lines[j]
                if not sub:
                    j += 1
                    continue
                if HOTEL_START_RE.match(sub) or sub.startswith("[看全部住宿]") or sub.startswith("[在 Google Flights") or sub.startswith("「含機票」"):
                    break
                if "⭐" in sub:
                    rm = re.search(r"⭐\s*([\d.]+)", sub)
                    if rm:
                        hotel["rating"] = rm.group(1)
                if "♨️" in sub:
                    hotel["public_bath"] = True
                if "📍" in sub:
                    am = re.search(r"📍\s*([^・\n]+)", sub)
                    if am:
                        area = am.group(1).strip()
                        if area != "位置未確認":
                            hotel["area"] = area
                if "房型未確認" in sub:
                    hotel["room_type"] = "房型未確認"
                    hotel["room_confirmed"] = False
                elif hotel["room_type"] is None:
                    for part in sub.split("・"):
                        p = part.strip()
                        if any(k in p for k in ("雙人房", "雙床房", "小雙人房", "三人房", "家庭房", "套房", "和室", "單人房", "標準房", "客房", "私人房")) or re.search(r"\b(double|twin|queen|king|single|suite|studio|standard)\b", p, re.I):
                            cleaned = p.lstrip("✅❔ ").strip()
                            hotel["room_type"] = cleaned
                            hotel["room_confirmed"] = ("未確認" not in p) and (not p.startswith("❔"))
                            break
                if sub.startswith("每晚含稅"):
                    hotel["nightly"] = parse_amount(sub)
                elif sub.startswith("在 ["):
                    lm = MD_LINK_RE.search(sub)
                    if lm:
                        hotel["site_name"] = lm.group(1).strip()
                        raw_url = lm.group(2).strip()
                        hotel["_raw_booking_url"] = raw_url
                        hotel["booking_url"] = clean_booking_url(raw_url)
                elif re.match(r"^\d+晚", sub):
                    hotel["stay_total"] = parse_amount(sub)
                    if "含機票" in sub:
                        amts = _MONEY.amounts(sub)
                        if len(amts) >= 2:
                            hotel["combined_total"] = parse_amount(amts[1])
                elif "人含機票" in sub:
                    hotel["combined_total"] = parse_amount(sub)
                elif sub.startswith("每人 "):
                    hotel["per_person_total"] = parse_amount(sub)
                j += 1
            if hotel["room_type"] is None:
                hotel["room_type"] = "房型未確認"
                hotel["room_confirmed"] = False
            wrong_country = is_wrong_country_overseas_hotel(city, hotel)
            hotel.pop("_raw_booking_url", None)
            if not wrong_country:
                data["hotels"].append(hotel)
            i = j
            continue

        # Flight lines
        if ln.startswith("📊"):
            fl["market"] = ln.lstrip("📊 ").strip()
        elif ln.startswith("✈️ "):
            lm = MD_LINK_RE.search(ln)
            if lm:
                label, url = lm.group(1).strip(), clean_booking_url(lm.group(2).strip())
                if label.startswith("去 "):
                    fl["outbound_text"] = label[2:].strip()
                    fl["outbound_url"] = url
                elif "來回每人" in label:
                    fl["per_person"] = parse_amount(label)
                    fl["outbound_url"] = url
        elif ln.startswith("[回 "):
            lm = MD_LINK_RE.search(ln)
            if lm:
                fl["inbound_text"] = lm.group(1).strip()[2:].strip()
                fl["inbound_url"] = clean_booking_url(lm.group(2).strip())
                fl["separate_tickets"] = True
        elif ln.startswith("回 "):
            fl["inbound_text"] = ln[2:].strip()
        elif ln.startswith("來回每人"):
            fl["per_person"] = parse_amount(ln)
        elif "＋托運行李" in ln:
            fl["bag_estimate_per_person"] = parse_amount(ln)
        elif ln.startswith("分開訂兩張票"):
            fl["separate_tickets"] = True
        elif ln.startswith("[在 Google Flights 看全部航班]"):
            lm = MD_LINK_RE.search(ln)
            if lm:
                fl["all_flights_url"] = clean_booking_url(lm.group(2).strip())
        elif ln.startswith("[看全部住宿]"):
            lm = MD_LINK_RE.search(ln)
            if lm:
                data["all_hotels_url"] = clean_booking_url(lm.group(2).strip())
        i += 1

    # Determine baggage status (exact 3-case rule)
    if no_booking_page:
        fl["baggage_status"] = "excluded"
    elif fl["bag_estimate_per_person"] is not None:
        fl["baggage_status"] = "estimated"
    elif fl["outbound_text"] and fl["inbound_text"]:
        fl["baggage_status"] = "included"
    else:
        fl["baggage_status"] = "excluded"

    if fl["per_person"] is None and not data["hotels"]:
        data["status"] = "no_flights"
        data["reason"] = "未讀到有效航班或住宿價格"

    return data


TRACKING_QUERY_KEYS = {
    "gclid", "gclsrc", "fbclid", "msclkid",
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "affiliatechannel",
}
BOOKING_KEEP_KEYS = {
    "dest_id", "highlighted_hotels", "dest_type",
    "checkin", "checkout", "group_adults", "group_children", "age", "req_children", "room1",
    "no_rooms", "lang", "selected_currency",
}


def _unwrap_google_clk(url):
    """If url is a Google Hotels /travel/lodging/clk wrapper, return (target_url, urlsplit(target_url))."""
    u = url.strip()
    parts = urlsplit(u)
    if "google." in parts.netloc.lower() and "/travel/lodging/clk" in parts.path:
        q = dict(parse_qsl(parts.query, keep_blank_values=False))
        target = q.get("pcurl") or q.get("url")
        if target and target.startswith(("http://", "https://")):
            return target, urlsplit(target)
    return u, parts


def clean_booking_url(url):
    """Unwrap Google lodging/clk click trackers and strip ad tracking params so Markdown cards stay concise."""
    if not url or not isinstance(url, str):
        return url
    u = url.strip()
    try:
        u, parts = _unwrap_google_clk(u)
        # Strip tracking bloat while keeping all functional flight/hotel booking params
        q_pairs = parse_qsl(parts.query, keep_blank_values=False)
        if not q_pairs:
            return u
        netloc_low = parts.netloc.lower()
        if "booking.com" in netloc_low and "searchresults" in parts.path.lower():
            filtered = [(k, v) for k, v in q_pairs if k in BOOKING_KEEP_KEYS]
            if filtered:
                return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(filtered), ""))
        filtered = [(k, v) for k, v in q_pairs if k.lower() not in TRACKING_QUERY_KEYS]
        if len(filtered) != len(q_pairs):
            return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(filtered), parts.fragment))
    except ValueError:
        return u
    return u


_TAIWAN_DEST_RE = re.compile(
    r"\b(taiwan|taipei|new taipei|beitou|wulai|tamsui|jinshan|jiufen|jiaoxi|luodong|suao|taichung|tainan|kaohsiung|hualien|taitung|yilan|kenting|penghu|kinmen|matsu|chiayi|alishan|nantou|sun moon lake|cingjing|hsinchu|keelung|miaoli|taoyuan)\b"
    r"|台灣|臺灣|台北|臺北|新北|北投|烏來|淡水|金山|九份|礁溪|羅東|蘇澳|台中|臺中|台南|臺南|高雄|花蓮|台東|臺東|宜蘭|墾丁|澎湖|日月潭|清境|阿里山",
    re.I,
)
# Exclude CJK place names overlapping Japanese wards/cities (台東區=Taito, 板橋區=Itabashi, 高雄=Takao).
_TAIWAN_HOTEL_RE = re.compile(
    r"\b(taipei|taiwan|ximen|ximending|wanhua|banqiao|kaohsiung|taichung|tainan|hualien|taitung|yilan|kenting|beitou|tamsui)\b"
    r"|台北|臺北|台灣|臺灣|西門|萬華|康定館|中和館|花蓮|宜蘭|墾丁|烏來|北投",
    re.I,
)
_TAIWAN_AREA_RE = re.compile(
    r"\b(taiwan|taipei|new taipei)\b|台灣|臺灣|台北|臺北|新北|萬華|西門",
    re.I,
)
_TAIWAN_TS_RE = re.compile(
    r"\b(taiwan|taipei|new taipei|wanhua|ximending|datong district|zhongzheng district|zhongshan district|da'?an district|xinyi district|songshan district|banqiao|zhonghe|yonghe|taichung|kaohsiung|tainan|taoyuan|hsinchu|keelung|wulai)\b"
    r"|台灣|臺灣|台北|臺北|新北|萬華|西門",
    re.I,
)
_BOOKING_CC_RE = re.compile(r"^/hotel/([a-z]{2})/", re.I)
_JAPAN_CITY_RE = re.compile(
    r"^(東京|大阪|京都|福岡|名古屋|札幌|沖繩|那霸|神戶|廣島|仙台|鹿兒島|熊本|長崎|函館|金澤|岡山|高松|松山|佐賀|大分|宮崎|新潟|富山|青森|秋田|靜岡|旭川|石垣|宮古島"
    r"|tokyo|osaka|kyoto|fukuoka|nagoya|sapporo|okinawa|naha|kobe|hiroshima|sendai|kagoshima|kumamoto|nagasaki|hakodate|kanazawa|okayama|takamatsu|matsuyama|saga|oita|miyazaki|niigata|toyama|aomori|akita|shizuoka|asahikawa|ishigaki|miyakojima)$",
    re.I,
)


def _unwrap_hotel_url(url):
    if not url or not isinstance(url, str):
        return None
    try:
        return _unwrap_google_clk(url)[1]
    except ValueError:
        return None


def _decode_google_ts(url):
    if not url or not isinstance(url, str):
        return None
    try:
        q = dict(parse_qsl(urlsplit(url.strip()).query, keep_blank_values=False))
        ts = q.get("ts")
        if not ts:
            return None
        padded = ts.replace("-", "+").replace("_", "/")
        padded += "=" * ((4 - len(padded) % 4) % 4)
        raw = base64.b64decode(padded).decode("utf-8", errors="ignore")
        cleaned = re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", raw)
        return re.sub(r"\s+", " ", cleaned).strip() or None
    except Exception:
        return None


def is_wrong_country_overseas_hotel(city, hotel):
    """Defense-in-depth guard: reject Taiwan/wrong-country hotels in overseas results."""
    city_s = (city or "").strip()
    is_tw_dest = bool(_TAIWAN_DEST_RE.search(city_s))
    is_jp_dest = bool(_JAPAN_CITY_RE.match(city_s))
    name = (hotel.get("name") or "").strip()
    area = (hotel.get("area") or "").strip()

    if not is_tw_dest:
        if _TAIWAN_HOTEL_RE.search(name) or (area and _TAIWAN_AREA_RE.search(area)):
            return True

    for key in ("_raw_booking_url", "booking_url", "google_url"):
        url = hotel.get(key)
        if not url:
            continue
        ts_loc = _decode_google_ts(url)
        if ts_loc and not is_tw_dest and _TAIWAN_TS_RE.search(ts_loc):
            return True
        parts = _unwrap_hotel_url(url)
        if not parts:
            continue
        host = parts.netloc.lower()
        q = dict(parse_qsl(parts.query, keep_blank_values=False))
        if host.endswith("booking.com"):
            m = _BOOKING_CC_RE.match(parts.path)
            if m:
                cc = m.group(1).lower()
                if is_jp_dest and cc != "jp":
                    return True
                if not is_tw_dest and cc == "tw":
                    return True
            xfc = (q.get("xfc") or "").upper()
            if xfc:
                if is_jp_dest and xfc != "JPY":
                    return True
                if not is_tw_dest and xfc == "TWD":
                    return True
        if host.endswith("agoda.com"):
            cur = (q.get("PartnerCurrency") or "").upper()
            if cur:
                if is_jp_dest and cur != "JPY":
                    return True
                if not is_tw_dest and cur == "TWD":
                    return True
        if not is_tw_dest and host.endswith(".tw") and re.search(r"taipei|taiwan|ximen", parts.path, re.I):
            return True
    return False


def _baggage_label(status):
    return {
        "included": "已含托運行李",
        "estimated": "含估算托運行李",
        "excluded": "未含托運行李",
    }.get(status, "行李未確認")


def _rank_overseas_hotels(parsed, *, top=2, show_unconfirmed=True):
    """Filter wrong-country hotels and prioritize confirmed room types (shared by card + multi-city compare)."""
    city = parsed.get("city") or ""
    hotels = [h for h in parsed.get("hotels", []) if not is_wrong_country_overseas_hotel(city, h)]
    confirmed = [h for h in hotels if h.get("room_confirmed")]
    if show_unconfirmed:
        return (confirmed + [h for h in hotels if not h.get("room_confirmed")])[:max(1, top)]
    return confirmed[:max(1, top)]


def format_overseas_card(parsed, budget=None, top=2, calendar_note=None, show_unconfirmed=True):
    """Render a deterministic, phone-ready Telegram message (<= 14 phone lines) from parsed data."""
    city = parsed["city"]
    out_s = short_date(parsed["outbound_date"])
    ret_s = short_date(parsed["return_date"])
    nights = parsed["nights"]
    days = nights + 1
    guests = parsed["guests"]
    header = f"{out_s}–{ret_s} {city} {days}天{nights}夜（{guests}人）"

    if parsed["status"] == "rate_limited":
        return f"{header}\n機票與住宿：這次沒讀到價格（Google 暫時限流），未確認。"
    if parsed["status"] != "ok":
        return f"{header}\n機票與住宿：這次沒讀到價格，未確認。"

    fl = parsed["flight"]
    bag_text = _baggage_label(fl["baggage_status"])
    if not show_unconfirmed and bag_text == "行李未確認":
        bag_text = ""
    per_flight = fl["per_person"] or 0
    if fl["bag_estimate_per_person"]:
        per_flight += fl["bag_estimate_per_person"]
    total_flight = per_flight * guests if per_flight else None

    ranked = _rank_overseas_hotels(parsed, top=top, show_unconfirmed=show_unconfirmed)

    lines = [header]
    if calendar_note:
        lines.append(f"⚠️ 行事曆：{calendar_note}")

    # Headline total (from top hotel if available, else flight-only)
    if ranked and ranked[0].get("combined_total"):
        best_total = ranked[0]["combined_total"]
        if budget is not None:
            diff = budget - best_total
            tail = f"預算剩 {money(diff)}" if diff >= 0 else f"超出預算 {money(-diff)}"
            lines.append(f"總計 {money(best_total)}（{tail}）")
        else:
            lines.append(f"總計 {money(best_total)}")
    elif total_flight is not None:
        bag_suffix = f"（{bag_text}）" if bag_text else ""
        lines.append(f"機票 {guests}人 {money(total_flight)}{bag_suffix}")

    # Flight block (always includes both airlines when they differ, times, baggage & clickable link)
    if fl["outbound_text"] and fl["inbound_text"]:
        out_airline = fl["outbound_text"].split()[0]
        in_airline = fl["inbound_text"].split()[0]
        same_airline = (out_airline == in_airline)
        airline_hdr = out_airline if same_airline else f"{out_airline}／{in_airline}"
        flight_amt = f" {guests}人 {money(total_flight)}" if total_flight else ""
        bag_suffix = f"（{bag_text}）" if bag_text else ""
        lines.append(f"✈️ {airline_hdr}{flight_amt}{bag_suffix}")
        out_time = fl["outbound_text"][len(out_airline):].strip() if fl["outbound_text"].startswith(out_airline) else fl["outbound_text"]
        in_time = fl["inbound_text"][len(in_airline):].strip() if fl["inbound_text"].startswith(in_airline) else fl["inbound_text"]
        if same_airline:
            lines.append(f"• 去 {out_s} {out_time}｜回 {ret_s} {in_time}")
        else:
            lines.append(f"• 去 {out_s} {out_airline} {out_time}")
            lines.append(f"• 回 {ret_s} {in_airline} {in_time}")
        if fl["separate_tickets"] and fl["outbound_url"] and fl["inbound_url"]:
            link_line = f"• [去程機票]({fl['outbound_url']})／[回程機票]({fl['inbound_url']})"
        elif fl["outbound_url"]:
            link_line = f"• [機票訂票連結]({fl['outbound_url']})"
        elif fl["all_flights_url"]:
            link_line = f"• [查看航班]({fl['all_flights_url']})"
        else:
            link_line = None
        if link_line:
            if fl["all_flights_url"] and fl["all_flights_url"] != fl["outbound_url"]:
                link_line += f"｜[全部航班]({fl['all_flights_url']})"
            lines.append(link_line)
    else:
        flight_url = fl["outbound_url"] or fl["all_flights_url"]
        link_part = f"｜[看航班]({flight_url})" if flight_url else ""
        amt_part = f"{guests}人 {money(total_flight)}" if total_flight else ("價格未確認" if show_unconfirmed else "")
        bag_suffix = f"（{bag_text}）" if bag_text else ""
        if amt_part or link_part:
            lines.append(f"✈️ 機票 {amt_part}{bag_suffix}{link_part}".strip())

    # Hotel block (always includes full name, room type, verified stay/nightly price, clickable booking link)
    marks = "①②③"
    if not ranked:
        all_h = f"｜[看住宿]({parsed['all_hotels_url']})" if parsed.get("all_hotels_url") else ""
        if show_unconfirmed:
            lines.append(f"🏨 住宿：這次沒讀到價格，未確認{all_h}")
        elif all_h:
            lines.append(f"🏨 住宿：這次沒讀到確認房型{all_h}")
    else:
        for idx, h in enumerate(ranked):
            mark = marks[idx] if idx < len(marks) else f"{idx + 1}."
            room = f"（{h['room_type']}）" if h.get("room_type") else ""
            lines.append(f"🏨 {mark} {h['name']}{room}")
            parts = []
            if h.get("stay_total") is not None:
                parts.append(f"{nights}晚 {money(h['stay_total'])}")
            elif h.get("nightly") is not None:
                parts.append(f"每晚 {money(h['nightly'])}")
            elif show_unconfirmed:
                parts.append("住宿總價未確認")
            if idx > 0 and h.get("combined_total") is not None:
                parts.append(f"合計 {money(h['combined_total'])}")
            if h.get("rating"):
                parts.append(f"⭐{h['rating']}")
            if h.get("area"):
                parts.append(h["area"])
            site_lbl = h.get("site_name") or "訂房"
            if h.get("booking_url"):
                parts.append(f"[{site_lbl}]({h['booking_url']})")
            lines.append("• " + "｜".join(parts))

    return "\n".join(lines)


FOREIGN_CURRENCY_RE = re.compile(
    r"日圓|日幣|円|JPY|美金|美元|USD|歐元|EUR|韓元|韓幣|KRW|港幣|HKD|英鎊|GBP",
    re.I,
)


def owner_quoted_budget(prefs):
    """Return TWD entire-trip budget amount ONLY when preferences.json carries the owner's own quote."""
    b = prefs.get("budget") if isinstance(prefs, dict) else None
    if isinstance(b, dict) and b.get("amount") and b.get("quote"):
        raw_currency = b.get("currency")
        if raw_currency:
            currency = str(raw_currency).upper()
        else:
            if FOREIGN_CURRENCY_RE.search(str(b.get("quote"))):
                return None
            currency = "TWD"
        scope = b.get("scope") or "entire_trip"
        if currency != "TWD" or scope != "entire_trip":
            return None
        try:
            val = int(b["amount"])
            return val if val > 0 else None
        except (TypeError, ValueError):
            return None
    return None


JAPAN_COMPARE_CITIES = ("福岡", "大阪", "沖繩", "東京")
JAPAN_CITY_ZH = {
    "Okinawa": "沖繩", "Naha": "那霸", "Ishigaki": "石垣島", "Miyakojima": "宮古島",
    "Fukuoka": "福岡", "Saga": "佐賀", "Miyazaki": "宮崎", "Oita": "大分",
    "Kumamoto": "熊本", "Kagoshima": "鹿兒島", "Nagasaki": "長崎", "Kitakyushu": "北九州",
    "Osaka": "大阪", "Kyoto": "京都", "Kobe": "神戶", "Okayama": "岡山", "Hiroshima": "廣島",
    "Takamatsu": "高松", "Matsuyama": "松山", "Kochi": "高知", "Tokushima": "德島",
    "Tokyo": "東京", "Nagoya": "名古屋", "Shizuoka": "靜岡", "Niigata": "新潟", "Toyama": "富山",
    "Sendai": "仙台", "Akita": "秋田", "Fukushima": "福島", "Aomori": "青森", "Yamagata": "山形",
    "Sapporo": "札幌", "Hakodate": "函館", "Asahikawa": "旭川", "Kushiro": "釧路", "Obihiro": "帶廣",
}


def default_trip_bot_db(root):
    return Path(root) / "profiles" / "trip" / "projects" / "trip-bot" / "data" / "trip-bot.db"


def query_japan_sql_rankings(db_path, *, nights=4, outbound=None, max_age_hours=72):
    """Rank all scanned Japanese cities in trip-bot.db by cheapest recent direct round-trip flight price.
    Prefers observations matching tripLength and within ±14 days of outbound when available.
    Returns (total_cities_count, [(en_city, zh_city, min_price_int), ...])."""
    import sqlite3
    path = Path(db_path)
    if not path.is_file():
        return 0, []
    preferred_len = "weekend" if nights <= 4 else ("week" if nights <= 9 else "two_weeks")
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=max_age_hours)).strftime("%Y-%m-%dT%H:%M:%S")
    target_date = dt.date.fromisoformat(outbound) if outbound else None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
        try:
            rows = con.execute(
                """
                SELECT o.city, o.price, w.tripLength, o.outboundDate
                FROM observations o
                JOIN watches w ON o.watchId = w.id
                WHERE w.regionLabel = '日本' AND w.active = 1
                  AND o.stops = 0 AND o.scannedAt >= ?
                """,
                (cutoff,),
            ).fetchall()
        finally:
            con.close()
    except (sqlite3.Error, OSError):
        return 0, []
    if not rows:
        return 0, []
    all_cities = set()
    near_pref, pref, fallback = {}, {}, {}
    for city_en, price, tlen, ob_str in rows:
        if not city_en or price is None:
            continue
        p_int = int(round(float(price)))
        if p_int <= 0:
            continue
        all_cities.add(city_en)
        is_near = False
        if target_date and ob_str:
            try:
                is_near = abs((dt.date.fromisoformat(str(ob_str)[:10]) - target_date).days) <= 14
            except ValueError:
                is_near = False
        if is_near and tlen == preferred_len:
            if city_en not in near_pref or p_int < near_pref[city_en]:
                near_pref[city_en] = p_int
        if tlen == preferred_len:
            if city_en not in pref or p_int < pref[city_en]:
                pref[city_en] = p_int
        if city_en not in fallback or p_int < fallback[city_en]:
            fallback[city_en] = p_int
    merged = {c: near_pref.get(c, pref.get(c, fallback[c])) for c in all_cities}
    ranked = sorted(
        [(c, JAPAN_CITY_ZH.get(c, c), p) for c, p in merged.items()],
        key=lambda row: (row[2], row[1]),
    )
    return len(all_cities), ranked


def format_sql_japan_line(total_cities, sql_ranked, *, max_show=3):
    """Render a compact 2-line SQL flight benchmark footer (phone-width safe) across scanned Japan cities."""
    if not sql_ranked:
        return ""
    top_rows = sql_ranked[:max_show]
    _, first_zh, first_price = top_rows[0]
    parts = [f"{first_zh} {money(first_price)}"]
    for _, zh, price in top_rows[1:]:
        diff = price - first_price
        parts.append(f"{zh} 同價" if diff == 0 else f"{zh} 貴 {money(diff)}")
    return f"📊 已掃 {total_cities} 城近期機票參考（每人）\n• " + "｜".join(parts)


def resolve_overseas_cities(city_arg):
    """Expand '日本' or comma/slash/pause-separated city lists into a deduplicated list of cities."""
    raw = (city_arg or "").strip()
    if raw in ("日本", "Japan", "japan", "JP", "jp"):
        return list(JAPAN_COMPARE_CITIES)
    parts = [p.strip() for p in re.split(r"[,，、/]+", raw) if p.strip()]
    seen, out = set(), []
    for p in parts:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out or [raw]


def _overseas_best_total(parsed, show_unconfirmed=True):
    """Return cheapest confirmed-room flight + hotel combined total for multi-city comparison, or None."""
    ranked = _rank_overseas_hotels(parsed, top=1, show_unconfirmed=False)
    if ranked and ranked[0].get("combined_total"):
        return ranked[0]["combined_total"]
    return None


def format_compare_line(city_results, show_unconfirmed=True):
    """Render a compact 1-line NT$-difference comparison footer across compared cities."""
    priced = [(c, t) for c, t, _ in city_results if t is not None]
    unpriced = [c for c, t, _ in city_results if t is None]
    if not priced:
        names = "、".join(c for c, _, _ in city_results)
        return f"📊 比價：{names} 皆未確認" if names else ""
    winner_city, winner_total = priced[0]
    suffix = "（最便宜）" if len(priced) >= 2 else ""
    parts = [f"{winner_city} {money(winner_total)}{suffix}"]
    for city, total in priced[1:]:
        diff = total - winner_total
        parts.append(f"{city} 同價" if diff == 0 else f"{city} 貴 {money(diff)}")
    if unpriced:
        parts.append(f"{'、'.join(unpriced)} 未確認")
    return "📊 比價：" + "｜".join(parts)


def _fetch_one_overseas_city(cmd_prefix, cwd, city, outbound, ret, guests, timeout=300):
    env = {**os.environ, "NODE_OPTIONS": "--disable-warning=ExperimentalWarning"}
    proc = subprocess.run(
        [*cmd_prefix, "plan", city, outbound, ret, str(guests)],
        cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=timeout,
    )
    raw_text = (proc.stdout or "") + ("\n" + proc.stderr if proc.returncode else "")
    return proc.returncode, raw_text


def cmd_overseas(args):
    root = Path(args.hermes_root or default_hermes_root())
    prefs = read_json_safe(root / "shared" / "travel-workflow" / "preferences.json")
    guests = args.guests or default_guests(prefs)
    budget = args.budget if args.budget is not None else owner_quoted_budget(prefs)
    show_unconfirmed = prefs.get("show_unconfirmed", True) is not False
    cities = resolve_overseas_cities(args.city)
    is_japan_auto = (args.city or "").strip() in ("日本", "Japan", "japan", "JP", "jp")
    trip_db = Path(args.trip_db) if getattr(args, "trip_db", None) else default_trip_bot_db(root)

    if is_japan_auto and not args.raw_output:
        nights = max(1, (dt.date.fromisoformat(args.ret) - dt.date.fromisoformat(args.outbound)).days)
        total_sql_cities, sql_ranked = query_japan_sql_rankings(trip_db, nights=nights, outbound=args.outbound)
    else:
        total_sql_cities, sql_ranked = 0, []

    if is_japan_auto and sql_ranked and not args.raw_output:
        cmd_prefix, cwd = resolve_scanner_cmd(root)
        if not cmd_prefix:
            print("找不到機票住宿掃描器（trip-bot 或 scanner/）；請先安裝 scanner 相依套件。", file=sys.stderr)
            return 1
        cal_note = check_calendar_conflict(args.outbound, args.ret, root)
        # Live-verify starting from the cheapest SQL city; stop on first confirmed flight+hotel (max 3 tries)
        winner_parsed = None
        fallback_parsed = None
        tried = []
        for city_en, city_zh, _sql_p in sql_ranked[:3]:
            try:
                rc, txt = _fetch_one_overseas_city(cmd_prefix, cwd, city_en, args.outbound, args.ret, guests, 180)
                if rc != 0 and "Google 暫時限流" not in txt and "這次沒讀到航班" not in txt:
                    print(f"[{city_zh}] 掃描器執行失敗（exit {rc}）：{txt.strip()[:160]}", file=sys.stderr)
            except Exception as exc:
                print(f"[{city_zh}] 查詢逾時或失敗：{exc}", file=sys.stderr)
                txt = "這次沒讀到航班：查詢逾時"
            p = parse_deals_plan(txt, city_zh, args.outbound, args.ret, guests)
            best_t = _overseas_best_total(p, show_unconfirmed=False)
            tried.append({"city": city_zh, "live_total": best_t})
            if fallback_parsed is None:
                fallback_parsed = p
            if p.get("status") == "rate_limited":
                break  # Google is cooling down; do not hammer cities #2/#3 into the same block
            if best_t is not None:
                winner_parsed = p
                break
        parsed = winner_parsed or fallback_parsed
        compare_line = format_sql_japan_line(total_sql_cities, sql_ranked, max_show=3)
        comparison_json = {
            "source": "trip_bot_sql",
            "total_cities": total_sql_cities,
            "sql_top": [{"city": zh, "flight_per_person": pr} for _, zh, pr in sql_ranked[:8]],
            "live_checked": tried,
        }
    elif len(cities) == 1:
        city = cities[0]
        if args.raw_output:
            raw_text = Path(args.raw_output).read_text(encoding="utf-8")
            cal_note = None
        else:
            cmd_prefix, cwd = resolve_scanner_cmd(root)
            if not cmd_prefix:
                print("找不到機票住宿掃描器（trip-bot 或 scanner/）；請先安裝 scanner 相依套件。", file=sys.stderr)
                return 1
            with ThreadPoolExecutor(max_workers=2) as pool:
                cal_future = pool.submit(check_calendar_conflict, args.outbound, args.ret, root)
                rc, raw_text = _fetch_one_overseas_city(cmd_prefix, cwd, city, args.outbound, args.ret, guests)
                cal_note = cal_future.result()
            if rc != 0 and "Google 暫時限流" not in raw_text and "這次沒讀到航班" not in raw_text:
                print(f"掃描器執行失敗（exit {rc}）：{raw_text.strip()[:300]}", file=sys.stderr)
                return 1
        parsed = parse_deals_plan(raw_text, city, args.outbound, args.ret, guests)
        compare_line = ""
        comparison_json = None
    else:
        city_raws = {}
        if args.raw_output:
            raw_paths = [p.strip() for p in str(args.raw_output).split(",") if p.strip()]
            if len(raw_paths) != len(cities):
                print(f"--raw-output 檔案數（{len(raw_paths)}）與城市數（{len(cities)}）不符。", file=sys.stderr)
                return 1
            for c, p in zip(cities, raw_paths):
                city_raws[c] = Path(p).read_text(encoding="utf-8")
            cal_note = None
        else:
            cmd_prefix, cwd = resolve_scanner_cmd(root)
            if not cmd_prefix:
                print("找不到機票住宿掃描器（trip-bot 或 scanner/）；請先安裝 scanner 相依套件。", file=sys.stderr)
                return 1
            cal_note = check_calendar_conflict(args.outbound, args.ret, root)
            # Run sequentially to avoid shared browser lock and Google Flights concurrent rate-limiting
            rate_limited = False
            for c in cities:
                if rate_limited:
                    city_raws[c] = "Google 暫時限流"
                    continue
                try:
                    rc, txt = _fetch_one_overseas_city(cmd_prefix, cwd, c, args.outbound, args.ret, guests, 150)
                    if rc != 0 and "Google 暫時限流" not in txt and "這次沒讀到航班" not in txt:
                        print(f"[{c}] 掃描器執行失敗（exit {rc}）：{txt.strip()[:160]}", file=sys.stderr)
                    city_raws[c] = txt
                    if "Google 暫時限流" in txt:
                        rate_limited = True
                except Exception as exc:
                    print(f"[{c}] 查詢逾時或失敗：{exc}", file=sys.stderr)
                    city_raws[c] = f"這次沒讀到航班：{exc}"
        city_results = []
        for c in cities:
            p = parse_deals_plan(city_raws.get(c, ""), c, args.outbound, args.ret, guests)
            city_results.append((c, _overseas_best_total(p, show_unconfirmed=show_unconfirmed), p))
        city_results.sort(key=lambda row: (row[1] is None, row[1] if row[1] is not None else 0))
        parsed = city_results[0][2]
        compare_line = format_compare_line(city_results, show_unconfirmed=show_unconfirmed)
        comparison_json = [{"city": c, "total": t} for c, t, _ in city_results]

    phone_check = load_module("phone_check", "phone-check.py")

    def _render(top_n):
        body = format_overseas_card(parsed, budget=budget, top=top_n, calendar_note=cal_note, show_unconfirmed=show_unconfirmed)
        return f"{body}\n{compare_line}" if compare_line else body

    message = _render(args.top)
    report = phone_check.check(message)
    # Auto-trim to 1 hotel if 2 hotels pushed past the 14-line phone limit or 1150-char raw Markdown budget
    if (report["problems"] and args.top > 1 and any(p.get("kind") == "too_long" for p in report["problems"])) \
            or (len(message) > 1150 and args.top > 1):
        shorter = _render(1)
        shorter_report = phone_check.check(shorter)
        if not shorter_report["problems"]:
            message, report = shorter, shorter_report

    if args.json:
        payload = {"parsed": parsed, "message": message, "phone_check": report}
        if comparison_json is not None:
            payload["comparison"] = comparison_json
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if not report["problems"] else 1
    if report["problems"]:
        for p in report["problems"]:
            print(f"- {p['kind']}: {p.get('text', '')} {p.get('hint', '')}".strip(), file=sys.stderr)
        return 1
    print("已通過 phone-check.py 手機排版檢查，可直接原樣送出。", file=sys.stderr)
    print(message)
    return 0


# ---------------------------------------------------------------------------
# Local: auto-pick from places.json + parallel live price fetch + format-plan
# ---------------------------------------------------------------------------

OVERNIGHT_HINTS = ("住宿", "雙人房", "兩人房", "二人房", "三人房", "四人房", "家庭房", "單人房", "雙床房", "標準房", "精緻", "雅緻", "和室", "客房", "一晚", "套房", "每晚", "房型", "一大床", "兩小床")
DAY_HINTS = ("湯屋", "泡湯", "大眾池", "裸湯", "小時", "分鐘", "門票", "入場", "入園", "全票", "雙人池", "風呂")
BAD_ITEM_HEADS = ("價位資訊", "收費標準", "價格表", "價目表", "費用說明", "房價表", "平假日定義", "溫泉房型", "營運時間及收費", "時間及票價", "預約政策", "溫泉介紹", "飯店服務")


GIFT_VALUE_RE = re.compile(rf"(?:市值|價值)[\s約高達：:]*(?:{_MONEY.PRICE.pattern})", _MONEY.PRICE.flags)


def _extract_prices_from_line(line):
    cleaned = GIFT_VALUE_RE.sub("", line or "")
    vals = []
    for token in _MONEY.PRICE.findall(cleaned):
        digits = re.sub(r"\D", "", token)
        if digits.isdigit():
            val = int(digits)
            if 50 <= val <= 100000:
                vals.append(val)
    return vals


def _clean_room_label(line, fallback):
    parts = [p.strip() for p in (line or "").split("｜") if p.strip()]
    candidates = []
    if len(parts) >= 2:
        # Prefer the specific room/item segment after a generic section heading (e.g. 平假日定義｜山景溫泉湯屋：...)
        first_head = re.sub(r"[（(][^）)]*[）)]", "", parts[0].split("：")[0].split(":")[0]).strip()
        second_head = re.sub(r"[（(][^）)]*[）)]", "", parts[-1].split("：")[0].split(":")[0]).strip()
        if any(b in first_head for b in BAD_ITEM_HEADS) or len(first_head) > 16 or any(k in first_head for k in ("旺季", "淡季")):
            candidates.extend([second_head, first_head])
        else:
            candidates.extend([first_head, second_head])
    elif parts:
        candidates.append(re.sub(r"[（(][^）)]*[）)]", "", parts[0].split("：")[0].split(":")[0]).strip())
    for head in candidates:
        head = re.sub(r"^[■•‧・\-\s]+", "", head).strip()
        head = re.sub(r"\s*[/／]\s*(?:房型及房價|房型價格|房價表|價目表)\s*$", "", head).strip()
        if head and len(head) <= 16 and not any(b in head for b in BAD_ITEM_HEADS) and not _MONEY.PRICE.search(head):
            return head
    return fallback


PURE_NOISE_HINTS = (
    "加價", "加購", "加人", "加床", "加時", "加收", "酌收", "逾時", "延時", "每加",
    "毛巾", "礦泉水", "沐浴品", "清潔費", "押金", "折抵", "憑券", "拆床", "加單人被", "加棉被",
    "車資", "單程", "退款", "退訂", "處理費", "熱水", "冷水", "其他收費",
    "優待票", "敬老", "孩童", "兒童票", "愛心票", "罰鍰",
)
MEAL_SUBITEM_HINTS = ("享用", "套餐", "贈送", "另加", "另計", "停車")
MONTH_RANGE_RE = re.compile(r"(?P<a>1[0-2]|0?[1-9])\s*月?\s*[-–~～－〜至到]\s*(?P<b>1[0-2]|0?[1-9])\s*月")
DATE_RANGE_RE = re.compile(
    r"(?:(?P<y1>\d{4})[/-])?(?P<m1>1[0-2]|0?[1-9])/(?P<d1>\d{1,2})\s*[-–~～－〜至到]\s*"
    r"(?:(?P<y2>\d{4})[/-])?(?P<m2>1[0-2]|0?[1-9])/(?P<d2>\d{1,2})"
)


def _normalize_day_words(text):
    t = re.sub(r"平\s+日", "平日", text or "")
    t = re.sub(r"假\s+日", "假日", t)
    t = re.sub(r"定\s+價", "定價", t)
    return t.replace("非假日", "平日")


def _is_subitem_or_noise(line):
    body = (line or "").split("｜")[-1]
    if any(k in body for k in PURE_NOISE_HINTS) or any(k in (line or "") for k in ("罰鍰", "車資", "退款", "退訂", "其他收費")):
        return True
    if any(k in line for k in MEAL_SUBITEM_HINTS):
        if not any(k in line for k in OVERNIGHT_HINTS) and not any(k in line for k in DAY_HINTS):
            return True
    return False


def _in_month_range(month, start_m, end_m):
    return load_module("page_evidence", "page_evidence.py").in_months(month, (start_m, end_m))


def _explicit_month_ranges(line):
    ranges = [(int(m["a"]), int(m["b"])) for m in MONTH_RANGE_RE.finditer(line or "")]
    for m in DATE_RANGE_RE.finditer(line or ""):
        ranges.append((int(m["m1"]), int(m["m2"])))
    return ranges


def _is_expired_promo(line, trip_date):
    if not trip_date:
        return False
    end_dates = []
    for m in DATE_RANGE_RE.finditer(line or ""):
        y2 = m.group("y2") or m.group("y1")
        if y2:
            try:
                end_dates.append(dt.date(int(y2), int(m.group("m2")), int(m.group("d2"))))
            except ValueError:
                continue
    return bool(end_dates) and all(trip_date > end_d for end_d in end_dates)


def _price_for_day_type(line, is_weekend):
    """Extract the right price from a line like '旺季平日$2,600元、假日$3,000元' (ignoring section heading before ｜)."""
    body = (line or "").split("｜")[-1]
    norm = _normalize_day_words(body)
    if is_weekend and "假日" in norm:
        after = norm.split("假日", 1)[1]
        found = _extract_prices_from_line(after)
        if found:
            return found[0]
    if (not is_weekend) and "平日" in norm:
        after = norm.split("平日", 1)[1]
        # Stop before '假日' if both appear on one line
        after = after.split("假日", 1)[0]
        found = _extract_prices_from_line(after)
        if found:
            return found[0]
    prices = _extract_prices_from_line(norm)
    return min(prices) if prices else None


_LARGE_GROUP_RE = re.compile(r"包棟|(?<![-–~～\d])(?:[6-9]|1\d|2\d|六|七|八|九|十)\s*人")
_NORTH_ORIGIN_RE = re.compile(r"台北|臺北|新北|基隆|桃園|宜蘭")
_OFF_NORTH_COUNTY_RE = re.compile(r"苗栗|台中|臺中|彰化|南投|雲林|嘉義|台南|臺南|高雄|屏東|花蓮|台東|臺東|澎湖|金門|馬祖")
_NORTH_AREA_TOKENS = (
    "台北", "臺北", "新北", "基隆", "桃園", "宜蘭", "新竹",
    "北投", "士林", "淡水", "瑞芳", "九份", "烏來", "金山", "萬里", "石門", "三芝",
    "平溪", "深坑", "三峽", "鶯歌", "八里", "貢寮", "福隆", "大溪", "中壢", "龍潭",
    "礁溪", "羅東", "冬山", "頭城", "蘇澳", "員山", "三星", "五結", "壯圍", "板橋",
    "萬華", "中山", "中正", "大安", "信義", "松山", "文山", "內湖", "南港", "北埔", "內灣", "尖石",
)


def _is_north_taiwan_area(area):
    a = (area or "").strip()
    if not a or _OFF_NORTH_COUNTY_RE.search(a):
        return False
    return any(tok in a for tok in _NORTH_AREA_TOKENS)


def _room_capacity(line):
    if any(k in line for k in ("四人房", "4人房", "家庭房", "四人", "家庭湯屋")):
        return 4
    if any(k in line for k in ("三人房", "3人房", "三人")):
        return 3
    if any(k in line for k in ("單人房", "1人房")):
        return 1
    return 2


def select_best_price_line(lines, *, nights=0, guests=2, is_weekend=True, month=None, trip_date=None,
                           cheaper_than=None, budget=None, kind=""):
    """Pick the best matching (label, unit_price, qty) from page-prices.py lines without guessing seasons."""
    if isinstance(trip_date, str):
        trip_date = dt.date.fromisoformat(trip_date)
    if trip_date is not None and month is None:
        month = trip_date.month

    # Detect ambiguous un-dated 淡季/旺季 or 夏季/冬季 pairs so we never guess a venue's season months
    undated_peak = any(("旺季" in ln or "冬季" in ln) and not _explicit_month_ranges(ln) for ln in (lines or []))
    undated_off = any(("淡季" in ln or "夏季" in ln) and not _explicit_month_ranges(ln) for ln in (lines or []))
    has_ambiguous_seasons = undated_peak and undated_off

    scored = []
    for ln in lines or []:
        if _is_subitem_or_noise(ln):
            continue
        if guests <= 4 and _LARGE_GROUP_RE.search(ln):
            continue
        if _is_expired_promo(ln, trip_date):
            continue
        unit = _price_for_day_type(ln, is_weekend)
        if unit is None:
            continue

        # Season check: ONLY filter by explicit month/date ranges printed on the page; never guess!
        ranges = _explicit_month_ranges(ln)
        if month is not None and ranges:
            if not any(_in_month_range(month, a, b) for a, b in ranges):
                continue
        elif month is not None and has_ambiguous_seasons and not ranges:
            if any(k in ln for k in ("淡季", "旺季", "夏季", "冬季")):
                continue

        # Day-of-week check on the price body (after ｜) so a heading like '平假日定義' doesn't mask '/ 平日'
        body = ln.split("｜")[-1]
        norm = _normalize_day_words(body)
        weekend_pen = 0
        if is_weekend and "平日" in norm and "假日" not in norm and "平假日" not in norm:
            weekend_pen = 2
        elif (not is_weekend) and "假日" in norm and "平日" not in norm and "平假日" not in norm:
            weekend_pen = 2
        # Prefer actual 平日/假日 rates over rack rate 定價 when day-specific rates exist
        if "定價" in norm and "平日" not in norm and "假日" not in norm:
            weekend_pen += 1

        mode_score = 0
        if nights > 0:
            if unit < 600:
                continue  # overnight room rate in Taiwan is never under NT$600 (filters blanket/meal/discount lines)
            has_day_only = any(k in ln for k in ("湯屋", "分鐘", "小時", "泡湯", "大眾池", "裸湯", "風呂"))
            has_overnight = any(k in ln for k in OVERNIGHT_HINTS)
            if has_day_only or not has_overnight:
                continue  # overnight stays must match an explicit room/stay line, never a bathhouse/hourly room
            mode_score = -2
        else:
            if any(k in ln for k in DAY_HINTS):
                mode_score = -2
            elif any(k in ln for k in ("住宿", "雙人房", "一晚", "客房")):
                mode_score = 2

        per_person = (
            any(k in ln for k in ("/人", "每人", "一位", "成人", "全票", "每張", "單人", "大眾池", "裸湯", "門票", "入場", "入園"))
            and not any(k in ln for k in ("雙人", "2人", "兩人", "四人", "4人", "三人", "3人", "家庭", "湯屋"))
        )
        if per_person:
            qty = max(1, guests) * (nights if nights > 0 else 1)
        else:
            cap = _room_capacity(ln)
            rooms = max(1, (guests + cap - 1) // cap)
            qty = rooms * (nights if nights > 0 else 1)
        total = unit * qty
        if cheaper_than is not None and total >= cheaper_than:
            continue
        if budget is not None and total > budget * 1.5:
            continue
        fallback = "雙人房" if nights > 0 else ("雙人湯屋" if "溫泉" in kind else "門票")
        label = _clean_room_label(ln, fallback)
        scored.append((mode_score + weekend_pen, total, label, unit, qty))

    if not scored:
        return None
    scored.sort(key=lambda x: (x[0], x[1]))
    _, _, label, unit, qty = scored[0]
    return label, unit, qty


def default_guests(prefs):
    if isinstance(prefs, dict):
        for key in ("traveler_count", "party_size"):
            val = prefs.get(key)
            if isinstance(val, int) and val > 0:
                return val
    return 2


def transport_text(prefs, area):
    if not isinstance(prefs, dict):
        return f"開車或大眾運輸前往{area or '目的地'}"
    no_transit = (
        prefs.get("public_transit") is False
        or (isinstance(prefs.get("transport_mode"), dict) and prefs["transport_mode"].get("public_transit") is False)
        or (isinstance(prefs.get("transport_mode"), str) and "不搭大眾運輸" in prefs["transport_mode"])
    )
    origin = prefs.get("origin") or (prefs["transport_mode"].get("origin") if isinstance(prefs.get("transport_mode"), dict) else None)
    short_origin = re.sub(r"（[^）]*）", "", origin or "").strip()
    if no_transit:
        prefix = f"從{short_origin}" if short_origin else ""
        return f"{prefix}開車／騎車前往{area or '目的地'}"
    return f"開車或大眾運輸前往{area or '目的地'}"


def pick_mixed_candidates(places_mod, all_places, history, *, kind=None, area=None, name=None, interests=None, now=None, limit=9):
    if name:
        return places_mod.candidates(all_places, history, kind=kind, area=area, now=now, name=name)[:limit]
    if kind:
        return places_mod.candidates(all_places, history, kind=kind, area=area, now=now)[:limit]
    # Mix across preferred interests so 3 packages aren't all the same kind
    buckets = []
    kinds_order = list(interests or []) or list(places_mod.KINDS)
    seen_kinds = set()
    for k in kinds_order:
        if k in seen_kinds:
            continue
        seen_kinds.add(k)
        c = places_mod.candidates(all_places, history, kind=k, area=area, now=now)
        if c:
            buckets.append(c)
    # Also add remaining usable places in case interests didn't cover everything
    rest = places_mod.candidates(all_places, history, kind=None, area=area, now=now)
    picked, seen_names = [], set()
    idx = 0
    while len(picked) < limit and any(idx < len(b) for b in buckets):
        for b in buckets:
            if idx < len(b):
                p = b[idx]
                key = p.get("name", "")
                if key not in seen_names:
                    seen_names.add(key)
                    picked.append(p)
                    if len(picked) >= limit:
                        break
        idx += 1
    for p in rest:
        if len(picked) >= limit:
            break
        key = p.get("name", "")
        if key not in seen_names:
            seen_names.add(key)
            picked.append(p)
    return picked


KIND_ALIASES = {
    "泡湯": "溫泉", "湯屋": "溫泉", "溫泉湯屋": "溫泉", "泡溫泉": "溫泉", "溫泉泡湯": "溫泉",
    "過夜": "住宿", "飯店": "住宿", "民宿": "住宿", "旅館": "住宿", "住一晚": "住宿",
    "步道": "自然步道、看風景", "爬山": "自然步道、看風景", "健行": "自然步道、看風景",
    "踏青": "自然步道、看風景", "風景": "自然步道、看風景", "自然步道": "自然步道、看風景", "看風景": "自然步道、看風景",
    "海灘": "海邊", "沙灘": "海邊", "看海": "海邊", "玩水": "海邊",
    "老街": "老街、小吃、夜市", "小吃": "老街、小吃、夜市", "夜市": "老街、小吃、夜市", "美食": "老街、小吃、夜市",
}


def normalize_kind(kind):
    if not kind:
        return None
    k = kind.strip()
    if k in KIND_ALIASES:
        return KIND_ALIASES[k]
    for alias, canonical in KIND_ALIASES.items():
        if alias in k:
            return canonical
    return k


def _cached_candidate_price(place, *, nights, guests, is_weekend, trip_date, cheaper_than, budget):
    """Best cached total from places.db for price-cap candidate prioritization (returns None if unknown/unsuitable)."""
    prices = place.get("prices") or []
    if prices:
        picked = select_best_price_line(
            prices, nights=nights, guests=guests, is_weekend=is_weekend,
            trip_date=trip_date, cheaper_than=cheaper_than, budget=budget, kind=place.get("kind", ""),
        )
        if picked:
            return picked[1] * picked[2]
    if nights == 0 and place.get("free") in (True, "unlisted"):
        return 0
    return None


def _select_local_candidates(places_mod, all_places, history, *, prefs, effective_kind, area, name_filter,
                             nights, guests, is_weekend, trip_date, cheaper_than, budget, limit):
    """Pick local candidates with Northern Taiwan priority for short trips and affordability priority under price caps."""
    has_cap = (budget is not None) or (cheaper_than is not None)
    scan_limit = max(15, limit) if has_cap else max(6, limit)
    origin = prefs.get("origin") or (prefs.get("transport_mode", {}).get("origin") if isinstance(prefs.get("transport_mode"), dict) else "")
    interests = prefs.get("interests") if not effective_kind else None

    def _pick_from(pool, req_area, req_name):
        if has_cap:
            # Pull a broader pool first so affordable cached inns aren't starved behind expensive hotels
            raw = pick_mixed_candidates(
                places_mod, pool, history,
                kind=effective_kind, area=req_area, name=req_name,
                interests=interests, limit=max(40, scan_limit),
            )
            scored = []
            for idx, p in enumerate(raw):
                est = _cached_candidate_price(
                    p, nights=nights, guests=guests, is_weekend=is_weekend,
                    trip_date=trip_date, cheaper_than=cheaper_than, budget=budget,
                )
                # Tier 0: cached price fits cap (cheapest first); Tier 1: unknown/unfit (original order)
                scored.append((0 if est is not None else 1, est if est is not None else 10**9, idx, p))
            scored.sort(key=lambda row: (row[0], row[1], row[2]))
            return [row[3] for row in scored[:scan_limit]]
        return pick_mixed_candidates(
            places_mod, pool, history,
            kind=effective_kind, area=req_area, name=req_name,
            interests=interests, limit=scan_limit,
        )

    if not area and not name_filter and nights <= 1 and _NORTH_ORIGIN_RE.search(str(origin or "")):
        north_pool = [p for p in all_places if _is_north_taiwan_area(p.get("area", ""))]
        north_cands = _pick_from(north_pool, None, None)
        if len(north_cands) >= 3:
            return north_cands
    return _pick_from(all_places, area, name_filter)


def parse_deals_hotels(raw_text, city, checkin_date, checkout_date, guests):
    """Parse `deals hotels` stdout into structured hotel data (no flight requirement)."""
    parsed = parse_deals_plan(raw_text, city, checkin_date, checkout_date, guests)
    if parsed["status"] == "rate_limited":
        return parsed
    rooms_needed = max(1, (max(1, int(guests or 2)) + 1) // 2)
    nights = parsed["nights"]
    for h in parsed["hotels"]:
        if h.get("stay_total") is None and h.get("nightly") is not None:
            h["stay_total"] = h["nightly"] * nights * rooms_needed
    if parsed["hotels"]:
        parsed["status"] = "ok"
        parsed["reason"] = None
    else:
        parsed["status"] = "no_hotels"
        parsed["reason"] = "未讀到住宿價格"
    return parsed


_TW_SCANNER_AREAS = (
    "礁溪", "羅東", "蘇澳", "宜蘭", "北投", "烏來", "淡水", "金山", "九份", "台北", "新北",
    "桃園", "新竹", "苗栗", "台中", "日月潭", "清境", "南投", "阿里山", "嘉義", "台南",
    "高雄", "墾丁", "花蓮", "台東", "澎湖",
)


_TW_AREA_ALIASES = {
    "瑞芳": "九份", "平溪": "九份", "萬里": "金山", "三芝": "淡水", "八里": "淡水",
    "板橋": "新北", "新莊": "新北", "三峽": "新北", "中和": "新北", "永和": "新北", "林口": "新北",
    "頭城": "宜蘭", "冬山": "宜蘭", "五結": "宜蘭", "三星": "宜蘭", "員山": "宜蘭",
    "埔里": "南投", "溪頭": "南投", "魚池": "日月潭", "恆春": "墾丁", "關山": "台東", "池上": "台東", "知本": "台東",
}


def _taiwan_live_areas(area, effective_kind, prefs, nights):
    """Map requested local area/preferences to 1-2 scanner-supported Taiwan hotel search areas.
    Never passes unmapped areas raw to the scanner so Taiwan cache/profile isolation always holds."""
    if area:
        cleaned = area.strip().replace("臺", "台")
        for kw in _TW_SCANNER_AREAS:
            if kw in cleaned:
                return [kw]
        for alias, target in _TW_AREA_ALIASES.items():
            if alias in cleaned:
                return [target]
        return []
    origin = prefs.get("origin") or (prefs.get("transport_mode", {}).get("origin") if isinstance(prefs.get("transport_mode"), dict) else "")
    if nights <= 1 and _NORTH_ORIGIN_RE.search(str(origin or "")):
        return ["礁溪", "北投"] if effective_kind == "溫泉" else ["礁溪", "台北"]
    return ["宜蘭", "台中"]


def fetch_live_taiwan_hotels(area, checkin_iso, checkout_iso, guests, hermes_root, *, raw_output=None, timeout=90):
    """Query live Taiwan Google Hotels / Booking via scanner `hotels` command (no Google Flights)."""
    if raw_output:
        raw_text = Path(raw_output).read_text(encoding="utf-8", errors="replace")
        return parse_deals_hotels(raw_text, area, checkin_iso, checkout_iso, guests)
    cmd, sdir = resolve_scanner_cmd(hermes_root)
    if not cmd:
        return {"status": "unavailable", "reason": "找不到飯店掃描器", "hotels": []}
    try:
        proc = subprocess.run(
            [*cmd, "hotels", area, checkin_iso, checkout_iso, str(guests)],
            cwd=str(sdir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"status": "error", "reason": f"飯店查詢逾時或失敗：{exc}", "hotels": []}
    combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return parse_deals_hotels(combined, area, checkin_iso, checkout_iso, guests)


def _format_live_hotel_entry(hotel, *, query_area, prefs, budget, format_mod):
    """Convert one live Google Hotels / Booking entry into a verified local package dict."""
    total = hotel.get("stay_total")
    if total is None or total <= 0:
        return None
    name = (hotel.get("name") or "").strip()
    if not name:
        return None
    booking_url = clean_booking_url(hotel.get("booking_url") or hotel.get("google_url") or "")
    if not booking_url:
        return None
    if budget is not None:
        diff = budget - total
        tail = f"預算剩 {money(diff)}" if diff >= 0 else f"超出預算 {money(-diff)}"
        total_line = f"總計 {money(total)}（{tail}）"
    else:
        total_line = f"總計 {money(total)}"
    room = hotel.get("room_type") if hotel.get("room_confirmed") else None
    area_lbl = (hotel.get("area") or "").strip()
    if not area_lbl or area_lbl == "位置未確認":
        area_lbl = query_area
    transport = transport_text(prefs, area_lbl)
    note = f"⭐{hotel['rating']}" if hotel.get("rating") else None
    site_lbl = (hotel.get("site_name") or "訂房").strip()
    maps_url = f"https://www.google.com/maps/search/?api=1&query={quote(name)}"
    links = f"📍 [地圖]({maps_url}) 🏨 [{site_lbl}]({booking_url})"
    ident = format_mod.place_identity(name, booking_url, None, area_lbl)
    return {
        "total": total,
        "place": name,
        "room": room,
        "total_line": total_line,
        "transport": transport,
        "note": note,
        "links": links,
        "phone": None,
        "ident": ident,
        "source": "live",
    }


def _render_merged_packages(header, entries, *, few_reason, history_path, for_clarify, format_mod, save_history=False):
    """Render mixed static + live verified packages in format-plan.py's exact phone-width card format."""
    entries = sorted(entries, key=lambda e: e["total"])[:len(format_mod.MARKS)]
    now = time.time()
    identities = [e["ident"] for e in entries]
    few = (few_reason or "").strip()
    problems = format_mod.repeat_problems(identities, format_mod.read_history(history_path), now, few)
    if problems:
        return None, problems
    lines = [f"{header}｜{few}" if few else f"{header}｜{len(entries)} 個方案，點連結就能訂"]
    for mark, entry in zip(format_mod.MARKS, entries):
        lines.append(f"{mark} {entry['place']}" + (f"｜{entry['room']}" if entry.get("room") else ""))
        lines.append(entry["total_line"])
        lines.append("｜".join(p for p in (f"交通：{entry['transport']}", entry.get("note")) if p))
        lines.append(entry["links"])
        if not entry.get("phone"):
            lines.append(format_mod.NO_PHONE)
    message = "\n".join(lines)
    problems = format_mod.checked(message, for_clarify)
    if not problems and save_history:
        format_mod.remember(history_path, identities, header, now)
    return message, problems


def cmd_local(args):
    root = Path(args.hermes_root or default_hermes_root())
    shared = root / "shared" / "travel-workflow"
    prefs_path = Path(args.preferences) if args.preferences else shared / "preferences.json"
    places_path = Path(args.places) if args.places else shared / "places.db"
    history_path = Path(args.history) if args.history else shared / "recommended.json"

    prefs = read_json_safe(prefs_path)
    guests = args.guests or default_guests(prefs)
    date_iso = args.date or next_saturday()
    nights = max(0, int(args.nights or 0))
    checkout_iso = (dt.date.fromisoformat(date_iso) + dt.timedelta(days=nights)).isoformat() if nights > 0 else None
    trip_date_obj = dt.date.fromisoformat(date_iso)
    is_weekend = trip_date_obj.weekday() >= 5
    budget = args.budget if args.budget is not None else owner_quoted_budget(prefs)

    places_mod = load_module("places", "places.py")
    prices_mod = load_module("page_prices", "page-prices.py")
    format_mod = load_module("format_plan", "format-plan.py")

    effective_kind = normalize_kind(args.kind) or ("住宿" if nights > 0 else None)
    all_places = places_mod.read_places(places_path)
    disq_names = []
    if nights > 0:
        disq = (prefs.get("hot_spring_stay") or {}).get("disqualified") or []
        disq_names = [re.split(r"[（(]", str(d))[0].strip() for d in disq if str(d).strip()]
        if disq_names:
            all_places = [p for p in all_places if not any(dn and dn in (p.get("name") or "") for dn in disq_names)]
    history = format_mod.read_history(history_path)
    name_filter = getattr(args, "name", None)
    raw_hotels_output = getattr(args, "raw_hotels_output", None)
    can_live_hotels = (
        nights > 0
        and checkout_iso is not None
        and not name_filter
        and (bool(raw_hotels_output) or not args.html_file)
    )

    cands = _select_local_candidates(
        places_mod, all_places, history,
        prefs=prefs, effective_kind=effective_kind, area=args.area, name_filter=name_filter,
        nights=nights, guests=guests, is_weekend=is_weekend, trip_date=trip_date_obj,
        cheaper_than=args.cheaper_than, budget=budget, limit=args.limit,
    )
    if not cands and not can_live_hotels:
        parts = [f"地區={args.area or '不限'}", f"類型={effective_kind or '不限'}"]
        if name_filter:
            parts.insert(0, f"名稱={name_filter}")
        print(f"地點庫沒有符合條件的地方（{'、'.join(parts)}）；"
              "請用 web_search 找官網後用 travel.py add-place 收錄。", file=sys.stderr)
        return 1

    cal_note = check_calendar_conflict(date_iso, checkout_iso or date_iso, root)
    fetch_args = SimpleNamespace(hermes_root=root, html_file=args.html_file, timeout=args.timeout)

    # Build format-plan.py package objects from verified live pages
    def make_pkg(place, room, transport, item, no_fee_listed, official, phone, phone_source):
        return SimpleNamespace(
            place=place, room=room, transport=transport, dates=None, note=None,
            item=item, no_fee_listed=no_fee_listed, official=official,
            booking=None, booking_label=None, phone=phone, phone_source=phone_source,
            photo=None, photo_caption=None, date=None, checkin=None, checkout=None,
        )

    def _collect_packages(cand_list, cur_nights):
        urls = [c["price_page"] for c in cand_list]
        fetched = prices_mod.read_all(urls, fetch_args)
        pkgs, reasons, readable = [], set(), 0
        for cand, (url, page, err) in zip(cand_list, fetched):
            if err or page is None:
                reasons.add("其他候選頁今天讀不到價格")
                continue
            readable += 1
            _title, price_lines, phones = page
            phone = (phones[0].split()[-1] if phones else "") or None
            phone_source = url if phone else None
            transport = transport_text(prefs, cand.get("area"))
            picked_price = select_best_price_line(
                price_lines, nights=cur_nights, guests=guests, is_weekend=is_weekend,
                trip_date=trip_date_obj, cheaper_than=args.cheaper_than, budget=budget, kind=cand.get("kind", ""),
            )
            if picked_price:
                label, unit, qty = picked_price
                item_spec = f"{label}={unit}x{qty}@{url}" if qty > 1 else f"{label}={unit}@{url}"
                pkgs.append(make_pkg(
                    cand["name"], label, transport, [item_spec], None,
                    cand.get("official") or url, phone, phone_source,
                ))
            elif cand.get("free") is True and cur_nights == 0:
                pkgs.append(make_pkg(
                    cand["name"], "免費入園", transport, [f"門票=0@{url}"], None,
                    cand.get("official") or url, phone, phone_source,
                ))
            elif cand.get("free") == "unlisted" and cur_nights == 0:
                pkgs.append(make_pkg(
                    cand["name"], "未列收費景點", transport, [], url,
                    cand.get("official") or url, phone, phone_source,
                ))
            else:
                if args.cheaper_than is not None:
                    reasons.add("其他候選比原方案貴或未符合價格門檻")
                else:
                    reasons.add("其他候選頁今天沒找到符合條件的價格")
        return pkgs, reasons, readable

    all_pkg_objs, skip_reasons, readable_count = _collect_packages(cands, nights) if cands else ([], set(), 0)

    # Filter out any single static package whose cost/link validation fails, keeping up to 3 valid ones
    common_base = dict(
        budget=budget, date=date_iso, checkin=date_iso, checkout=checkout_iso,
        guests=guests, for_clarify=args.for_clarify,
        hermes_root=root, records=None, preferences=prefs_path if prefs_path.is_file() else None,
        history=history_path, official=None, booking=None, booking_label=None,
        phone=None, phone_source=None,
    )

    def _validate_static(raw_pkgs, cur_common_base):
        valid_objs, valid_entries, seen, static_notes = [], [], [], []
        for cand_pkg in raw_pkgs:
            if len(valid_objs) >= 3:
                break
            ident = format_mod.place_identity(cand_pkg.place, cand_pkg.official, cand_pkg.phone)
            if any(format_mod.same_place(ident, prev) for prev in seen):
                skip_reasons.add("其餘候選為重複地點")
                continue
            probe_args = argparse.Namespace(**{**cur_common_base, **{k: v for k, v in vars(cand_pkg).items() if v not in (None, [])}})
            if cand_pkg.no_fee_listed:
                if format_mod.no_fee_problem(cand_pkg.no_fee_listed, SimpleNamespace(**cur_common_base)):
                    skip_reasons.add("其餘候選未通過官網核對")
                    continue
                total_amt = 0
                total_line = format_mod.NO_FEE_TOTAL
            else:
                cost_out, why = format_mod.run_costs(probe_args, static_notes)
                if why or not cost_out or "（全部未確認）" in cost_out.splitlines()[0]:
                    skip_reasons.add("其餘候選未通過價格核對")
                    continue
                total_amt = format_mod.total_of(cost_out)
                total_line = cost_out.splitlines()[0].strip()
            links_out, link_why = format_mod.run_links(probe_args)
            if link_why:
                skip_reasons.add("其餘候選連結未通過核對")
                continue
            valid_objs.append(cand_pkg)
            valid_entries.append({
                "total": total_amt,
                "place": cand_pkg.place.strip(),
                "room": cand_pkg.room.strip() if cand_pkg.room else None,
                "total_line": total_line,
                "transport": cand_pkg.transport,
                "note": cand_pkg.note,
                "links": format_mod.one_line_links(links_out),
                "phone": cand_pkg.phone,
                "ident": ident,
                "source": "static",
            })
            seen.append(ident)
        return valid_objs, valid_entries, seen, static_notes

    pkg_objs, static_entries, seen_identities, static_notes = _validate_static(all_pkg_objs, common_base)

    # 2026-12-06: For domestic Taiwan overnight stays, supplement static places.db with live
    # Google Hotels / Booking lookups whenever static official pages yield fewer than 3 options.
    live_entries = []
    live_checked = False
    if can_live_hotels and len(pkg_objs) < 3:
        query_areas = [args.area or "礁溪"] if raw_hotels_output else _taiwan_live_areas(args.area, effective_kind, prefs, nights)
        for q_area in query_areas:
            if len(pkg_objs) + len(live_entries) >= 3:
                break
            live_res = fetch_live_taiwan_hotels(
                q_area, date_iso, checkout_iso, guests, root, raw_output=raw_hotels_output,
            )
            if live_res["status"] == "rate_limited":
                skip_reasons.add("即時訂房查詢暫時限流")
                break
            if live_res["status"] == "error":
                skip_reasons.add("即時訂房查詢逾時")
                break
            if live_res["status"] in ("ok", "no_hotels"):
                live_checked = True
            live_hotels = sorted(
                live_res.get("hotels") or [],
                key=lambda h: (0 if h.get("room_confirmed") else 1, h.get("stay_total") or 10**9),
            )
            for h in live_hotels:
                if len(pkg_objs) + len(live_entries) >= 3:
                    break
                h_name = (h.get("name") or "").strip()
                if disq_names and any(dn and dn in h_name for dn in disq_names):
                    continue
                total_amt = h.get("stay_total")
                if total_amt is None or total_amt <= 0:
                    continue
                if args.cheaper_than is not None and total_amt >= args.cheaper_than:
                    skip_reasons.add("其他候選比原方案貴或未符合價格門檻")
                    continue
                if budget is not None and total_amt > budget:
                    skip_reasons.add("其他候選超出預算上限")
                    continue
                entry = _format_live_hotel_entry(
                    h, query_area=q_area, prefs=prefs, budget=budget, format_mod=format_mod,
                )
                if not entry:
                    continue
                if any(format_mod.same_place(entry["ident"], prev) for prev in seen_identities):
                    skip_reasons.add("其餘候選為重複地點")
                    continue
                live_entries.append(entry)
                seen_identities.append(entry["ident"])

    # 2026-12-06: when an overnight budget/price cap (e.g. --nights 1 --budget 1000) fits 0 hotels
    # across both static places.db and live Google Hotels, automatically fall back to day-trip options (nights=0).
    daytrip_fallback = False
    if (not pkg_objs and not live_entries and (readable_count > 0 or live_checked) and nights > 0
            and (budget is not None or args.cheaper_than is not None)
            and not name_filter and not args.html_file):
        day_cands = _select_local_candidates(
            places_mod, all_places, history,
            prefs=prefs, effective_kind=None, area=args.area, name_filter=None,
            nights=0, guests=guests, is_weekend=is_weekend, trip_date=trip_date_obj,
            cheaper_than=args.cheaper_than, budget=budget, limit=args.limit,
        )
        if day_cands:
            day_pkgs, day_reasons, _ = _collect_packages(day_cands, 0)
            if day_pkgs:
                day_common_base = {**common_base, "checkout": None}
                day_valid_objs, day_valid_entries, day_seen, day_notes = _validate_static(day_pkgs, day_common_base)
                if day_valid_objs:
                    pkg_objs, static_entries, seen_identities, static_notes = day_valid_objs, day_valid_entries, day_seen, day_notes
                    common_base = day_common_base
                    skip_reasons = day_reasons
                    nights, checkout_iso, effective_kind = 0, None, None
                    daytrip_fallback = True
                    cal_note = check_calendar_conflict(date_iso, date_iso, root)

    total_count = len(pkg_objs) + len(live_entries)
    if total_count == 0:
        print("地點庫與即時訂房今天都查不到符合條件的價格；請調整預算、日期或地區後重試。", file=sys.stderr)
        return 1

    # Header & concise user-facing few_reason (no internal jargon, single primary reason)
    date_label = f"{short_date(date_iso)}–{short_date(checkout_iso)}" if checkout_iso else short_date(date_iso)
    area_label = args.area or name_filter or ("一日遊" if daytrip_fallback else (effective_kind or "週末出遊"))
    fallback_note = "預算內無過夜改一日遊" if budget is not None else "無更便宜過夜改一日遊"
    header = (f"{date_label} {area_label} {guests}人（{fallback_note}）"
              if daytrip_fallback else f"{date_label} {area_label} {guests}人")
    default_reason = (f"地點庫中「{name_filter}」僅有這 {total_count} 間"
                      if name_filter else "目前能查到確認價的僅此幾家")
    primary_reason = next(iter(sorted(skip_reasons)), default_reason)
    few_reason = f"只有 {total_count} 間符合，因為{primary_reason}" if total_count < 3 else None

    merged_entries = sorted(static_entries + live_entries, key=lambda e: e["total"])[:len(format_mod.MARKS)]
    notes = list(static_notes) if live_entries else []
    final_live_entries = merged_entries
    if live_entries:
        message, problems = _render_merged_packages(
            header, merged_entries, few_reason=few_reason,
            history_path=history_path, for_clarify=args.for_clarify, format_mod=format_mod, save_history=False,
        )
        if problems and (budget is not None or args.cheaper_than is not None) and all("最近 " in p and "都推過" in p for p in problems):
            cap_reason = "只有這幾間符合，因為價格條件內能確認價格的僅此幾家"
            message, problems = _render_merged_packages(
                header, merged_entries, few_reason=cap_reason,
                history_path=history_path, for_clarify=args.for_clarify, format_mod=format_mod, save_history=False,
            )
    else:
        common = SimpleNamespace(header=header, few_reason=few_reason, **common_base)
        message, problems, notes = format_mod.build_packages(common, pkg_objs)
        if problems and (budget is not None or args.cheaper_than is not None) and all("最近 " in p and "都推過" in p for p in problems):
            cap_reason = "只有這幾間符合，因為價格條件內能確認官網價的僅此幾家"
            common = SimpleNamespace(header=header, few_reason=cap_reason, **common_base)
            message, problems, notes = format_mod.build_packages(common, pkg_objs)
    for note in notes:
        print(note, file=sys.stderr)
    if problems:
        for p in problems:
            print(f"- {p}", file=sys.stderr)
        return 1
    if cal_note:
        phone_check = load_module("phone_check", "phone-check.py")

        def _try_attach_cal(msg_text):
            for cal_line in (f"⚠️ 行事曆：{cal_note}", "⚠️ 行事曆有衝突，請先確認"):
                cand_msg = cal_line + "\n" + msg_text
                cal_problems = phone_check.check(cand_msg)["problems"]
                if args.for_clarify:
                    cal_problems = [p for p in cal_problems if p.get("kind") != "missing_photo"]
                if not cal_problems:
                    return cand_msg
            return None

        with_cal = _try_attach_cal(message)
        if with_cal is None and total_count > 1:
            if live_entries:
                trimmed_entries = merged_entries[:-1]
                trimmed_msg, trimmed_probs = _render_merged_packages(
                    header, trimmed_entries,
                    few_reason=f"行事曆有提醒，先列 {len(trimmed_entries)} 間方便手機閱讀",
                    history_path=history_path, for_clarify=args.for_clarify, format_mod=format_mod, save_history=False,
                )
                if not trimmed_probs:
                    with_cal = _try_attach_cal(trimmed_msg)
                    if with_cal is not None:
                        final_live_entries = trimmed_entries
                        total_count = len(trimmed_entries)
            else:
                trimmed_objs = pkg_objs[:-1]
                trimmed_common = SimpleNamespace(
                    header=header,
                    few_reason=f"行事曆有提醒，先列 {len(trimmed_objs)} 間方便手機閱讀",
                    **common_base,
                )
                trimmed_msg, trimmed_probs, _ = format_mod.build_packages(trimmed_common, trimmed_objs)
                if not trimmed_probs:
                    with_cal = _try_attach_cal(trimmed_msg)
                    if with_cal is not None:
                        pkg_objs = trimmed_objs
                        total_count = len(trimmed_objs)
        if with_cal is not None:
            message = with_cal
        else:
            print(f"⚠️ 行事曆：{cal_note}", file=sys.stderr)
    if live_entries:
        format_mod.remember(history_path, [e["ident"] for e in final_live_entries], header, time.time())
    if args.json:
        print(json.dumps({"header": header, "packages_count": total_count, "message": message}, ensure_ascii=False, indent=2))
        return 0
    print("已通過 phone-check.py 手機排版檢查，可直接原樣送出。", file=sys.stderr)
    print(message)
    return 0


# ---------------------------------------------------------------------------
# Unified CLI dispatch
# ---------------------------------------------------------------------------

PASSTHROUGH = {
    "detail": ("format-plan.py", []),
    "add-place": ("places.py", ["add"]),
    "harvest": ("places.py", ["harvest"]),
    "places": ("places.py", []),
    "photo": ("place-photo.py", []),
    "prices": ("page-prices.py", []),
    "schedule": ("calendar-check.py", []),
    "remind": ("trip-reminders.py", []),
    "check": ("phone-check.py", []),
}


def run_passthrough(command, rest):
    script_name, prefix = PASSTHROUGH[command]
    args_list = list(rest)
    if command == "add-place":
        for i, tok in enumerate(args_list):
            if tok == "--kind" and i + 1 < len(args_list):
                args_list[i + 1] = normalize_kind(args_list[i + 1]) or args_list[i + 1]
            elif tok.startswith("--kind="):
                val = tok.split("=", 1)[1]
                args_list[i] = "--kind=" + (normalize_kind(val) or val)
    proc = subprocess.run([sys.executable, str(HERE / script_name), *prefix, *args_list])
    return proc.returncode


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in PASSTHROUGH:
        return run_passthrough(argv[0], argv[1:])

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    ov = sub.add_parser("overseas", help="fetch flights + hotels directly and render phone-ready Telegram card")
    ov.add_argument("city", help="destination city, e.g. 福岡, 東京, 大阪")
    ov.add_argument("outbound", help="outbound date YYYY-MM-DD")
    ov.add_argument("ret", help="return date YYYY-MM-DD")
    ov.add_argument("--guests", type=int, help="number of travelers (default from preferences.json or 2)")
    ov.add_argument("--budget", type=int, help="whole-trip budget in NT$ (only pass if owner stated it)")
    ov.add_argument("--top", type=int, default=2, help="number of top hotels to show (default 2)")
    ov.add_argument("--json", action="store_true", help="output structured JSON")
    ov.add_argument("--hermes-root", help=argparse.SUPPRESS)
    ov.add_argument("--trip-db", help=argparse.SUPPRESS)  # deterministic SQL ranking tests
    ov.add_argument("--raw-output", help=argparse.SUPPRESS)  # deterministic tests

    loc = sub.add_parser("local", help="build 3 verified ready-to-book local packages in one step")
    loc.add_argument("--area", help="destination area, e.g. 礁溪, 烏來, 北投")
    loc.add_argument("--name", help="filter by place name, e.g. 晶泉丰旅, 瀧乃湯")
    loc.add_argument("--kind", help="category: 溫泉, 住宿, 自然步道、看風景, 海邊, 老街、小吃、夜市, 其他")
    loc.add_argument("--date", help="trip date YYYY-MM-DD (default: upcoming Saturday)")
    loc.add_argument("--nights", type=int, default=0, help="number of nights (0 = day trip)")
    loc.add_argument("--guests", type=int, help="number of travelers (default from preferences.json or 2)")
    loc.add_argument("--budget", type=int, help="whole-trip budget in NT$ (only pass if owner stated it)")
    loc.add_argument("--cheaper-than", type=int, help="only pick options cheaper than this NT$ amount")
    loc.add_argument("--limit", type=int, default=8, help="max candidate pages to check")
    loc.add_argument("--for-clarify", action="store_true", help="format for clarify button question")
    loc.add_argument("--json", action="store_true", help="output structured JSON")
    loc.add_argument("--hermes-root", help=argparse.SUPPRESS)
    loc.add_argument("--places", help=argparse.SUPPRESS)
    loc.add_argument("--history", help=argparse.SUPPRESS)
    loc.add_argument("--preferences", help=argparse.SUPPRESS)
    loc.add_argument("--html-file", help=argparse.SUPPRESS)
    loc.add_argument("--raw-hotels-output", help=argparse.SUPPRESS)  # deterministic tests for live Taiwan hotels
    loc.add_argument("--timeout", type=float, default=10, help=argparse.SUPPRESS)

    # Also register passthrough names in --help
    for name, (script, _) in PASSTHROUGH.items():
        sub.add_parser(name, help=f"delegate to {script}")

    args = parser.parse_args(argv)
    if args.command == "overseas":
        return cmd_overseas(args)
    if args.command == "local":
        return cmd_local(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
