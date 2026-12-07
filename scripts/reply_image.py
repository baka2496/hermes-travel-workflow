"""Turn a long Telegram reply into phone-sized pictures; links and phone numbers stay as text.

2026-12-04: 「能用圖片回答就用圖片，訊息太難排版了」 — Telegram shows a long plan, a comparison or a
table as a wall of wrapped lines. A reply that is long, has a table or a long list is drawn as one
or more pictures (720 px wide, at most 1280 px tall, which Telegram shows without shrinking).
The text that stays with it is the first line (the conclusion, also what the notification shows),
every link as a tappable 🔗 line (a picture cannot be tapped), the 📞 lines, and the reply's own
photos. A short reply stays text.

travel-reply-check calls convert() as its last step; it is also a command for trying a message:
  reply_image.py MESSAGE_FILE [--out DIR]   prints the reply that would be sent
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import uuid

WIDTH = 720
PAD = 40
SIZE = 30
HEAD_SIZE = 34
LINE = 1.5
MAX_HEIGHT = 1280
BG, INK, MUTED, LINK, RULE, HEAD_BG = "#fbfaf7", "#1f2328", "#6b7076", "#1a6fc4", "#d9d6cf", "#efece4"

# When a reply becomes pictures: past 6 phone lines (about 17 wide characters each), 4 list items or a table.
MAX_TEXT_LINES = 6
PHONE_LINE_WIDTH = 34  # half-width units on a phone line
MIN_LIST_ITEMS = 4

MARKDOWN_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
INLINE = re.compile(r"\*\*(.+?)\*\*|\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
TABLE_RULE = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
PACKAGE_HEAD = re.compile(r"^(?:[^\w\s]{1,2}\s*)?[①-⑳]")  # 「① 範例湯屋…」 or 「🏨 ① Randor…」
BULLET = re.compile(r"^(?:[-*•‧·]\s+|\d{1,2}[.)、]\s*|[①-⑳]\s*)")
CLOSING = set("，。、；：！？）」』】〉》,.;:!?)%")
FONT_DIR =Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"


def _font_path(*names):
    for name in names:
        path = FONT_DIR / name
        if path.is_file():
            return str(path)
    return None


REGULAR = _font_path("msjh.ttc", "NotoSansTC-VF.ttf", "mingliu.ttc")
BOLD = _font_path("msjhbd.ttc", "msjh.ttc", "NotoSansTC-VF.ttf")
EMOJI = _font_path("seguiemj.ttf")


def media_line(line):
    return line.strip().startswith("MEDIA:")


def width_units(text):
    text = MARKDOWN_LINK.sub(r"\1", text).replace("**", "")
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def is_table_line(line):
    s = line.strip()
    return s.startswith("|") or s.count("|") >= 2 or "│" in s


def should_render(text):
    """Long, tabular or list-heavy replies become pictures; a short answer stays text."""
    if not REGULAR:
        return False
    body = [l for l in text.strip("\n").splitlines() if not media_line(l)]
    if sum(1 for l in body if is_table_line(l)) >= 2:
        return True
    if sum(1 for l in body if BULLET.match(l.strip())) >= MIN_LIST_ITEMS:
        return True
    rows = sum(max(1, math.ceil(width_units(l) / PHONE_LINE_WIDTH)) if l.strip() else 0.5 for l in body)
    return rows > MAX_TEXT_LINES


# ---------- drawing ----------

def _fonts(size):
    from PIL import ImageFont
    regular = ImageFont.truetype(REGULAR, size)
    bold = ImageFont.truetype(BOLD, size)
    emoji = ImageFont.truetype(EMOJI, round(size * 0.92)) if EMOJI else None
    return {"regular": regular, "bold": bold, "emoji": emoji}


def is_emoji(ch):
    code = ord(ch)
    return code >= 0x1F000 or 0x2600 <= code < 0x27C0 or 0x2B00 <= code < 0x2C00 or code in (0x2934, 0x2935, 0x3030, 0x303D)


def spans(text):
    """[(text, style)] for one line: style is regular, bold or link."""
    out, pos = [], 0
    for m in INLINE.finditer(text):
        if m.start() > pos:
            out.append((text[pos:m.start()], "regular"))
        out.append((m.group(1), "bold") if m.group(1) is not None else (m.group(2), "link"))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], "regular"))
    return [(t.replace("__", ""), s) for t, s in out if t]


def tokens(span_list):
    """Break spans into wrap units: one CJK character, one emoji, or one Latin word with its space."""
    out = []
    for text, style in span_list:
        for piece in re.findall(r"[A-Za-z0-9$@#%&+./:,'’\-_~=]+\s*|\s+|.", text):
            # A joiner, or punctuation that must not start a line (2026-12-04: \u300c\uff0c\u884c\u8eca\u8981\u653e\u6162\u300d), stays
            # with the piece before it.
            if piece in ("\ufe0f", "\u200d") or (piece in CLOSING and out):
                if out:
                    out[-1] = (out[-1][0] + piece, out[-1][1])
                continue
            out.append((piece, style))
    return out


def piece_width(piece, style, fonts):
    total = 0.0
    for ch in piece:
        if ch in ("\ufe0f", "\u200d"):
            continue
        if is_emoji(ch) and fonts["emoji"]:
            total += fonts["emoji"].getlength(ch)
        else:
            total += fonts["bold" if style == "bold" else "regular"].getlength(ch)
    return total


def wrap(span_list, width, fonts, bold=False):
    """Lines of [(piece, style, x)] that fit width. bold: measured as draw_line(bold=True) draws them."""
    pieces = []
    for piece, style in tokens(span_list):
        style = "bold" if bold and style == "regular" else style
        if piece_width(piece, style, fonts) > width:  # a long word or bare address: break it anywhere
            pieces.extend((ch, style) for ch in piece)
        else:
            pieces.append((piece, style))
    lines, current, x = [], [], 0.0
    for piece, style in pieces:
        w = piece_width(piece, style, fonts)
        if current and x + w > width and piece.strip():
            lines.append(current)
            current, x = [], 0.0
        if not current and not piece.strip():
            continue
        current.append((piece, style, x))
        x += w
    if current:
        lines.append(current)
    return lines or [[]]


def draw_line(draw, line, x0, y, fonts, size, color=INK, bold=False):
    for piece, style, x in line:
        style = "bold" if bold and style == "regular" else style
        cx = x0 + x
        for ch in piece:
            if ch in ("\ufe0f", "\u200d"):
                continue
            if is_emoji(ch) and fonts["emoji"]:
                draw.text((cx, y + size * 0.08), ch, font=fonts["emoji"], embedded_color=True)
                cx += fonts["emoji"].getlength(ch)
                continue
            font = fonts["bold" if style == "bold" else "regular"]
            draw.text((cx, y), ch, font=font, fill=LINK if style == "link" else color)
            advance = font.getlength(ch)
            if style == "link":
                draw.line((cx, y + size * 1.22, cx + advance, y + size * 1.22), fill=LINK, width=2)
            cx += advance


def blocks(text):
    """The reply as drawable blocks: (kind, data)."""
    out, table = [], []
    for raw in text.strip("\n").splitlines():
        if media_line(raw):
            continue
        line = raw.rstrip()
        if is_table_line(line):
            if not TABLE_RULE.match(line.strip()):
                cells = [c.strip() for c in line.strip().strip("|│").replace("│", "|").split("|")]
                table.append(cells)
            continue
        if table:
            out.append(("table", table))
            table = []
        stripped = line.strip()
        if not stripped:
            out.append(("gap", None))
        elif not out:
            out.append(("head", stripped.lstrip("#").replace("**", "").strip()))  # the conclusion, as a title
        elif PACKAGE_HEAD.match(stripped):
            out.append(("package", stripped.replace("**", "")))
        elif stripped.startswith("#"):
            out.append(("head", stripped.lstrip("#").strip()))
        elif re.fullmatch(r"\*\*[^*]+\*\*[：:]?", stripped):
            out.append(("head", stripped.replace("**", "")))
        elif BULLET.match(stripped):
            marker = BULLET.match(stripped).group(0)
            out.append(("item", (marker.strip() if marker.strip() not in "-*" else "•", stripped[len(marker):])))
        else:
            out.append(("para", stripped))
    if table:
        out.append(("table", table))
    return out


def layout(block_list, fonts, head_fonts):
    """Each block as (height, painter) where painter(draw, y) draws it."""
    inner = WIDTH - 2 * PAD
    lh = SIZE * LINE
    out = []
    for kind, data in block_list:
        if kind == "gap":
            out.append((lh * 0.45, None))
        elif kind == "head":
            lines = wrap(spans(data), inner, head_fonts, bold=True)
            height = len(lines) * HEAD_SIZE * LINE + 6

            def paint(draw, y, lines=lines):
                for i, line in enumerate(lines):
                    draw_line(draw, line, PAD, y + i * HEAD_SIZE * LINE, head_fonts, HEAD_SIZE, bold=True)
            out.append((height, paint))
        elif kind == "package":
            lines = wrap(spans(data), inner, fonts, bold=True)
            top = lh * 0.6
            height = top + len(lines) * lh

            def paint(draw, y, lines=lines, top=top):
                draw.line((PAD, y + top * 0.4, WIDTH - PAD, y + top * 0.4), fill=RULE, width=2)
                for i, line in enumerate(lines):
                    draw_line(draw, line, PAD, y + top + i * lh, fonts, SIZE, bold=True)
            paint.starts_package = True  # a page break goes before it, not inside the package
            out.append((height, paint))
        elif kind in ("para", "item"):
            marker, body = data if kind == "item" else (None, data)
            indent = 0 if marker is None else max(piece_width(marker, "regular", fonts) + 12, SIZE * 1.1)
            # One part per wrapped line, so even a very long paragraph can continue on the next page.
            for i, line in enumerate(wrap(spans(body), inner - indent, fonts)):
                def paint(draw, y, line=line, marker=marker if i == 0 else None, indent=indent):
                    if marker:
                        draw_line(draw, [(marker, "regular", 0)], PAD, y, fonts, SIZE, color=MUTED)
                    draw_line(draw, line, PAD + indent, y, fonts, SIZE)
                out.append((lh, paint))
        elif kind == "table":
            out.append((lh * 0.25, None))
            out.extend(table_layout(data, fonts, inner))
            out.append((lh * 0.45, None))
    return out


def table_layout(rows, fonts, inner):
    """A table as one block per row, so a long table can continue on the next picture."""
    columns = max(len(r) for r in rows)
    rows = [r + [""] * (columns - len(r)) for r in rows]
    cell_pad = 12
    def plain(cell):
        return MARKDOWN_LINK.sub(r"\1", cell).replace("**", "")

    # Measured in bold: the header row is drawn bold.
    natural = [max(piece_width(plain(r[c]), "bold", fonts) for r in rows) + 2 * cell_pad for c in range(columns)]
    # The widest piece that cannot be broken (a price, a word) must fit, or it runs past the edge.
    least = [max(max((piece_width(p, "bold", fonts) for p, _ in tokens([(plain(r[c]), "regular")])), default=0)
                 for r in rows) + 2 * cell_pad for c in range(columns)]
    if sum(natural) <= inner:
        widths = [n + (inner - sum(natural)) / columns for n in natural]
    elif sum(least) >= inner:
        widths = [inner * m / sum(least) for m in least]
    else:
        spare, want = inner - sum(least), [max(0.0, n - m) for n, m in zip(natural, least)]
        widths = [m + (spare * w / sum(want) if sum(want) else spare / columns) for m, w in zip(least, want)]
    lh = SIZE * LINE
    out = []
    for index, row in enumerate(rows):
        header = index == 0 and len(rows) > 1
        cells = [wrap(spans(cell), widths[c] - 2 * cell_pad, fonts, bold=header) for c, cell in enumerate(row)]
        height = max(len(c) for c in cells) * lh + 2 * 8

        def paint(draw, y, cells=cells, height=height, header=header, first=index == 0):
            if header:
                draw.rectangle((PAD, y, WIDTH - PAD, y + height), fill=HEAD_BG)
            if first:
                draw.line((PAD, y, WIDTH - PAD, y), fill=RULE, width=2)
            x = PAD
            for c, lines in enumerate(cells):
                for i, line in enumerate(lines):
                    draw_line(draw, line, x + cell_pad, y + 8 + i * lh, fonts, SIZE, bold=header)
                x += widths[c]
                if c < len(cells) - 1:
                    draw.line((x, y, x, y + height), fill=RULE, width=1)
            draw.line((PAD, y + height, WIDTH - PAD, y + height), fill=RULE, width=2)
        out.append((height, paint))
    return out


def render(text, out_dir):
    """Draw the reply into pictures; returns their paths (one per page)."""
    from PIL import Image, ImageDraw
    fonts, head_fonts = _fonts(SIZE), _fonts(HEAD_SIZE)
    parts = layout(blocks(text), fonts, head_fonts)
    pages, page, used = [], [], 0.0
    room = MAX_HEIGHT - 2 * PAD
    for height, paint in parts:
        if page and used + height > room:
            # Move the unfinished package to the next page when this page stays at least half full.
            starts = [i for i, (_, p) in enumerate(page) if getattr(p, "starts_package", False)]
            cut = starts[-1] if starts and sum(h for h, _ in page[:starts[-1]]) >= room / 2 else len(page)
            pages.append(page[:cut])
            page = page[cut:]
            used = sum(h for h, _ in page)
            if page and used + height > room:  # the moved package and this part still do not fit
                pages.append(page)
                page, used = [], 0.0
        if not page and paint is None:
            continue  # no gap at the top of a page
        page.append((height, paint))
        used += height
    if page:
        pages.append(page)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for number, page in enumerate(pages, 1):
        height = math.ceil(sum(h for h, _ in page) + 2 * PAD)
        image = Image.new("RGB", (WIDTH, height), BG)
        draw = ImageDraw.Draw(image)
        y = PAD
        for h, paint in page:
            if paint:
                paint(draw, y)
            y += h
        if len(pages) > 1:
            label = f"{number}/{len(pages)}"
            draw.text((WIDTH - PAD - fonts["regular"].getlength(label) * 0.7, height - PAD * 0.8), label,
                      font=_fonts(round(SIZE * 0.7))["regular"], fill=MUTED)
        path = out_dir / f"reply-{digest}-{number}.png"
        image.save(path, optimize=True)
        # phone-check.py accepts a MEDIA picture only with a record of where it came from.
        record = {"kind": "reply-image", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        path.with_name(path.name + ".source.json").write_text(json.dumps(record), encoding="utf-8")
        paths.append(path)
    return paths


def text_part(text):
    """What stays as text: the first line, each link (tappable), 📞 lines, the reply's own photos."""
    lines = text.strip("\n").splitlines()
    body = [l.strip() for l in lines if l.strip() and not media_line(l)]
    first = next((l for l in body if not is_table_line(l)), body[0] if body else "")
    first = first.lstrip("#").strip()
    kept, seen, phones = [first], set(), []
    package = ""  # ①②③: which package a link or phone belongs to, so 「官網訂房」 twice is not ambiguous
    for line in body:
        table_row = is_table_line(line)  # its links still count; a row is not a package of its own
        marker = None if table_row else re.match(r"^(?:[^\w\s]{1,2}\s*)?([①-⑳])", line)
        if marker:
            package = marker.group(1) + " "
        if line == first:
            continue
        for link in MARKDOWN_LINK.finditer(line):
            url = link.group(2)
            if url not in seen:
                seen.add(url)
                before = re.findall(r"[①-⑳]", line[:link.start()])  # 「想過夜：① 礁溪，[官網訂房]」
                label = before[-1] + " " if before else ("" if table_row else package)
                kept.append(f"🔗 {label}[{link.group(1)}]({url})")
        # 「📞 03-…」, 「• 📞 03-…」, 「訂位 📞 03-…」, or a table cell (up to the next column). Like a
        # link, a phone belongs to the ①②③ written before it on its line, else to the current package.
        for phone in re.finditer(r"📞[^|│]*" if table_row else r"📞.*", line):
            before = re.findall(r"[①-⑳]", line[:phone.start()])
            owner = before[-1] if before else ("" if table_row else package.strip())
            phones.append(f"{phone.group(0).strip()}（{owner}）" if owner else phone.group(0).strip())
    kept += phones
    photos = [l.strip() for l in lines if media_line(l)]
    return kept, photos


def convert(text, out_dir):
    """The reply to send instead of text, or None to send text as it is."""
    try:
        if not isinstance(text, str) or not should_render(text):
            return None
        pictures = render(text, out_dir)
    except Exception:
        return None  # a picture that cannot be drawn is never a reason to lose the reply
    kept, photos = text_part(text)
    media = [f"MEDIA:{p.as_posix()}" for p in pictures]
    return "\n".join(kept + media + photos)


_LINK_ICON_RE = re.compile(r"(?:(?:📍|🏨|🔗|✈️?|🗺️?)\s*)?\[([^\]\n]+)\]\((https?://[^)\s]+)\)")


def strip_links_for_card(text, *, button_urls=None):
    """Remove markdown links that became Telegram URL buttons below the photo.
    Only strips the link token itself and adjacent separators—never alters commas or pipes inside
    prices or prose (e.g. NT$2,650 stays intact). Keeps phone numbers (📞 ...) intact."""
    out = []
    for idx, raw in enumerate(text.strip("\n").splitlines()):
        if media_line(raw):
            continue
        line = raw
        if idx == 0:
            line = line.replace("點連結就能訂", "點下方按鈕就能訂")
        if MARKDOWN_LINK.search(line):
            def _drop(match):
                url = match.group(2).strip()
                if button_urls is not None and url not in button_urls:
                    return match.group(0)
                return ""

            cleaned = _LINK_ICON_RE.sub(_drop, line)
            cleaned = re.sub(r"\s*[｜|/／]\s*(?=[｜|/／]|$)", "", cleaned)
            cleaned = re.sub(r"^[•·｜|/／\-*\s]+", "", cleaned)
            cleaned = re.sub(r"[｜|/／、，,\s]+$", "", cleaned)
            cleaned = re.sub(r" {2,}", " ", cleaned).strip()
            if not cleaned:
                continue
            line = cleaned
        out.append(line)
    return "\n".join(out)


def _button_icon(label, url):
    low_lbl = (label or "").lower()
    low_url = (url or "").lower()
    if "地圖" in label or "導航" in label or "maps.google" in low_url or "/maps/" in low_url:
        return "📍"
    if "機票" in label or "航班" in label or "google.com/travel/flights" in low_url:
        return "✈️"
    if any(k in low_lbl for k in ("官網", "訂房", "booking", "agoda", "trip", "google", "看住宿", "看價格")):
        return "🏨"
    return "🔗"


def inline_buttons(text, *, max_buttons=24):
    """Build Telegram InlineKeyboardButton URL rows grouped by package marker (①②③)."""
    lines = [l.strip() for l in (text or "").strip("\n").splitlines() if l.strip() and not media_line(l)]
    seen = set()
    groups = []  # list of (group_key, [btn, ...])
    group_map = {}
    package = ""
    total = 0

    for line in lines:
        table_row = is_table_line(line)
        marker = None if table_row else re.match(r"^(?:[^\w\s]{1,2}\s*)?([①-⑳])", line)
        if marker:
            package = marker.group(1)
        for m in MARKDOWN_LINK.finditer(line):
            if total >= max_buttons:
                break
            label, url = m.group(1).strip(), m.group(2).strip()
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            seen.add(url)
            before = re.findall(r"[①-⑳]", line[:m.start()])
            owner = before[-1] if before else ("" if table_row else package)
            icon = _button_icon(label, url)
            short_lbl = label[:16] + "…" if len(label) > 17 else label
            btn_text = f"{icon} {owner} {short_lbl}" if owner else f"{icon} {short_lbl}"
            btn = {"text": btn_text, "url": url}
            gkey = owner or "_other"
            if gkey not in group_map:
                group_map[gkey] = []
                groups.append((gkey, group_map[gkey]))
            group_map[gkey].append(btn)
            total += 1

    rows = []
    for gkey, btns in groups:
        per_row = 3 if gkey != "_other" else 2
        for i in range(0, len(btns), per_row):
            rows.append(btns[i:i + per_row])
    return rows


def _read_env_token(env_path):
    p = Path(env_path)
    if not p.is_file():
        return None
    try:
        for raw in p.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "TELEGRAM_BOT_TOKEN":
                val = v.strip().strip("\"'")
                return val or None
    except OSError:
        return None
    return None


def _read_telegram_token(home, *, owner_dir=None):
    """Read TELEGRAM_BOT_TOKEN strictly from the owning profile's .env when the session lives in a
    sub-profile (never falling back to a different bot's root .env). In single-profile mode where
    owner_dir == home, checks .env and then TELEGRAM_BOT_TOKEN env var."""
    home_p = Path(home).resolve() if home and Path(home).exists() else (Path(home) if home else None)
    owner_p = Path(owner_dir).resolve() if owner_dir and Path(owner_dir).exists() else (Path(owner_dir) if owner_dir else None)
    if owner_p is not None and home_p is not None and owner_p != home_p:
        return _read_env_token(owner_p / ".env")
    for base in (owner_p, home_p):
        if base:
            tok = _read_env_token(base / ".env")
            if tok:
                return tok
    return (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip() or None


def _candidate_profile_dirs(home, profile_dir=None):
    """Ordered unique directories that may hold state.db: profile_dir first, then home, then profiles/*."""
    dirs, seen = [], set()

    def _add(p):
        if not p:
            return
        path = Path(p)
        key = str(path.resolve()) if path.exists() else str(path)
        if key not in seen:
            seen.add(key)
            dirs.append(path)

    _add(profile_dir)
    _add(home)
    if home:
        profiles = Path(home) / "profiles"
        if profiles.is_dir():
            for child in sorted(profiles.iterdir()):
                if child.is_dir():
                    _add(child)
    return dirs


def _lookup_telegram_chat(session_id, home, *, profile_dir=None):
    """Return (chat_id, thread_id, owner_dir) for a Telegram session across profile/root state.db."""
    if not session_id:
        return None, None, None
    for base in _candidate_profile_dirs(home, profile_dir):
        db_path = base / "state.db"
        if not db_path.is_file():
            continue
        try:
            con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=3)
            try:
                row = con.execute(
                    "SELECT chat_id, thread_id FROM sessions WHERE id = ? AND source = 'telegram' LIMIT 1",
                    (session_id,),
                ).fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            continue
        if row and row[0]:
            return str(row[0]), (str(row[1]) if row[1] not in (None, "") else None), base
    return None, None, None


def _post_telegram_photo(token, chat_id, photo_path, *, thread_id=None, buttons=None, timeout=15):
    """Send one photo (with optional inline URL buttons) via Telegram Bot API sendPhoto."""
    boundary = f"----HermesCard{uuid.uuid4().hex}"
    parts = []

    def add_field(name, value):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8"))

    add_field("chat_id", str(chat_id))
    if thread_id:
        add_field("message_thread_id", str(thread_id))
    if buttons:
        add_field("reply_markup", json.dumps({"inline_keyboard": buttons}, ensure_ascii=False))

    p = Path(photo_path)
    img_bytes = p.read_bytes()
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{p.name}\"\r\n"
        f"Content-Type: image/png\r\n\r\n".encode("utf-8") + img_bytes + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return bool(data.get("ok"))


def send_telegram_photo_card(text, out_dir, *, session_id, home, profile_dir=None, timeout=15, sender=None):
    """Render `text` as clean phone-width card PNG(s) and send directly to Telegram with inline URL
    buttons attached right underneath the photo (zero separate text wall). Returns True once at least
    one card photo has been delivered (avoiding duplicate fallback sends), or False if none was sent."""
    sent_card = False
    try:
        if not isinstance(text, str) or not should_render(text):
            return False
        chat_id, thread_id, owner_dir = _lookup_telegram_chat(session_id, home, profile_dir=profile_dir)
        token = _read_telegram_token(home, owner_dir=owner_dir)
        if not token or not chat_id:
            return False
        buttons = inline_buttons(text)
        btn_urls = {btn["url"] for row in buttons for btn in row}
        card_text = strip_links_for_card(text, button_urls=btn_urls) if buttons else text
        pictures = render(card_text, out_dir)
        if not pictures:
            return False
        post = sender or _post_telegram_photo
        deadline = time.monotonic() + max(3.0, float(timeout))

        # Send card photo(s) + URL buttons FIRST so they get the full timeout budget and a failure on
        # page 1 leaves nothing sent (clean fallback with zero duplicate photos).
        for idx, pic in enumerate(pictures):
            rem = deadline - time.monotonic()
            if rem <= 0:
                return sent_card
            is_last = idx == len(pictures) - 1
            ok = post(
                token, chat_id, pic,
                thread_id=thread_id,
                buttons=(buttons if is_last and buttons else None),
                timeout=rem,
            )
            if ok:
                sent_card = True
            else:
                return sent_card
        # Send any reply-embedded venue MEDIA: photos after the card succeeds, if enough time remains.
        for raw in text.strip("\n").splitlines():
            if media_line(raw):
                extra = Path(raw.strip()[len("MEDIA:"):].strip())
                rem = deadline - time.monotonic()
                if extra.is_file() and rem >= 3.0:
                    post(token, chat_id, extra, thread_id=thread_id, buttons=None, timeout=rem)
        return sent_card
    except Exception:
        return sent_card


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", help="message file")
    parser.add_argument("--out", default=".", help="folder for the pictures (default: here)")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    text = Path(args.file).read_text(encoding="utf-8")
    result = convert(text, args.out)
    print(result if result is not None else text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
