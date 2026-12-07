"""scripts/reply_image.py: long Telegram replies go out as pictures, links and phones stay as text.

2026-12-04: 「能用圖片回答就用圖片，訊息太難排版了」. Drawing needs Pillow and a Chinese font
(Microsoft JhengHei on Windows); the drawing tests are skipped where either is missing.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest

import scratch

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("reply_image", REPO / "scripts" / "reply_image.py")
images = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(images)

try:
    import PIL  # noqa: F401
    CAN_DRAW = bool(images.REGULAR)
except ImportError:
    CAN_DRAW = False

SHORT = "收到；我目前使用的模型名稱是 gpt-6-luna。"
TABLE = """三個方案比一比（2人、12/14–15）
| 方案 | 住宿 | 交通 | 總計 |
|---|---|---|---|
| ① 礁溪 | 範例溫泉 和室雙人房 | 開車 50 分 | NT$3,200 |
| ② 烏來 | 範例湯屋 60 分鐘 | 公車 1 小時 | NT$1,398 |
| ③ 宜蘭市 | 範例旅館 雙人房（含早餐） | 火車 1 小時 10 分 | 未確認 |
- 想過夜：① 礁溪，[官網訂房](https://www.example.com/rooms)
📞 03-0000000"""
PACKAGES = """12/14–15 礁溪 2人：三個可直接訂的方案（便宜到貴）
① 範例湯屋 60 分鐘｜總計 NT$1,398
• 開車約 50 分鐘，當天來回
• [官網預約](https://www.example.com/a)
📞 03-0000001
② 範例溫泉 和室雙人房｜總計 NT$3,200
• [官網訂房](https://www.example.com/b)｜[Booking](https://www.booking.com/hotel/tw/b.html)
📞 03-0000002
③ 範例飯店 景觀雙人房｜總計 NT$5,860
• [官網訂房](https://www.example.com/c)
📞 03-0000003
來源：各家官網 12/4 查詢"""


def media_paths(reply):
    return [Path(l[len("MEDIA:"):]) for l in reply.splitlines() if l.startswith("MEDIA:")]


class WhenTests(unittest.TestCase):
    def test_a_short_answer_stays_text(self):
        self.assertFalse(images.should_render(SHORT))
        self.assertIsNone(images.convert(SHORT, scratch.new_dir("reply-image-")))

    def test_tables_lists_and_long_replies_become_pictures(self):
        if not images.REGULAR:
            self.skipTest("no Chinese font here")
        self.assertTrue(images.should_render(TABLE))
        self.assertTrue(images.should_render(PACKAGES))
        self.assertTrue(images.should_render("清單\n- a\n- b\n- c\n- d"))
        self.assertFalse(images.should_render("清單\n- a\n- b"))


class TextPartTests(unittest.TestCase):
    def test_links_and_phones_say_which_package_they_belong_to(self):
        kept, photos = images.text_part(PACKAGES + "\nMEDIA:C:/photos/room.jpg")
        self.assertEqual(kept[0], "12/14–15 礁溪 2人：三個可直接訂的方案（便宜到貴）")
        self.assertIn("🔗 ① [官網預約](https://www.example.com/a)", kept)
        self.assertIn("🔗 ② [官網訂房](https://www.example.com/b)", kept)
        self.assertIn("🔗 ② [Booking](https://www.booking.com/hotel/tw/b.html)", kept)
        self.assertIn("🔗 ③ [官網訂房](https://www.example.com/c)", kept)
        self.assertIn("📞 03-0000003（③）", kept)
        self.assertEqual(photos, ["MEDIA:C:/photos/room.jpg"])  # the reply's own photo still goes out

    def test_a_table_row_is_not_a_package_and_a_number_before_the_link_wins(self):
        kept, _ = images.text_part(TABLE)
        self.assertIn("🔗 ① [官網訂房](https://www.example.com/rooms)", kept)  # not ③, the last table row
        self.assertIn("📞 03-0000000", kept)


    def test_links_and_phones_inside_a_table_or_a_bullet_are_kept(self):
        # Cross-review 2026-12-04: a booking link in a table cell, or 「• 📞 …」, was dropped.
        text = ("比一比\n| 方案 | 訂房 | 電話 |\n|---|---|---|\n"
                "| ① 礁溪 | [官網](https://www.example.com/a) | 📞 03-0000001 |\n"
                "- 想過夜：② 烏來\n- 📞 03-0000002")
        kept, _ = images.text_part(text)
        self.assertIn("🔗 ① [官網](https://www.example.com/a)", kept)
        self.assertIn("📞 03-0000001（①）", kept)  # second review: a table row's phone says its package
        self.assertIn("📞 03-0000002", kept)

    def test_a_phone_belongs_to_the_package_written_before_it(self):
        kept, _ = images.text_part("比一比\n① 礁溪\n- 想過夜：② 烏來，📞 03-0000002\n- 📞 03-0000001")
        self.assertIn("📞 03-0000002（②）", kept)
        self.assertIn("📞 03-0000001（①）", kept)


def blank_right_margin(path):
    from PIL import Image
    with Image.open(path) as image:
        strip = image.crop((images.WIDTH - images.PAD + 3, 0, images.WIDTH, image.height)).convert("RGB")
        background = Image.new("RGB", (1, 1), images.BG).getpixel((0, 0))
        return {color for _, color in strip.getcolors(maxcolors=4096)} == {background}


@unittest.skipUnless(CAN_DRAW, "Pillow or a Chinese font is missing here")
class DrawingTests(unittest.TestCase):
    def convert(self, text):
        folder = Path(scratch.new_dir("reply-image-"))
        reply = images.convert(text, folder)
        self.assertIsNotNone(reply)
        return reply, media_paths(reply)

    def test_pictures_fit_telegram_and_carry_a_source_record(self):
        from PIL import Image
        reply, paths = self.convert(TABLE)
        self.assertEqual(len(paths), 1)
        for path in paths:
            with Image.open(path) as image:
                self.assertEqual(image.width, images.WIDTH)
                self.assertLessEqual(image.height, images.MAX_HEIGHT)
            record = json.loads(path.with_name(path.name + ".source.json").read_text(encoding="utf-8"))
            self.assertEqual(record["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertNotIn("|", reply)  # the table is in the picture, not in the text

    def test_phone_check_accepts_the_pictures(self):
        sys.path.insert(0, str(REPO / "scripts"))
        try:
            spec = importlib.util.spec_from_file_location("phone_check_for_images", REPO / "scripts" / "phone-check.py")
            phone_check = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(phone_check)
        finally:
            sys.path.remove(str(REPO / "scripts"))
        _, paths = self.convert(PACKAGES)
        for path in paths:
            self.assertIsNone(phone_check.photo_problem(str(path)))

    def test_nothing_is_drawn_past_the_right_margin(self):
        # 2026-12-04 trial: a price column was squeezed and NT$3,200 ran off the picture.
        _, paths = self.convert(TABLE)
        self.assertTrue(blank_right_margin(paths[0]))

    def test_no_page_is_taller_than_telegram_shows_sharply(self):
        # Second review 2026-12-04: a package moved to the next page, plus what came after it, made a
        # page taller than 1280 px; a very long paragraph could do the same.
        from PIL import Image
        filler = "\n".join(f"- 第 {i} 點說明" for i in range(14))
        long_paragraph = "很長的說明文字，" * 300
        cases = [f"標題\n{filler}\n① 方案一\n- 說明\n{long_paragraph}\n② 方案二\n- 說明",
                 f"標題\n{long_paragraph}"]
        for text in cases:
            with self.subTest(text=text[:20]):
                _, paths = self.convert(text)
                self.assertGreater(len(paths), 1)
                for path in paths:
                    with Image.open(path) as image:
                        self.assertLessEqual(image.height, images.MAX_HEIGHT, path.name)

    def test_bold_titles_long_words_and_odd_tables_stay_inside(self):
        # Cross-review 2026-12-04: bold text measured in the regular font, a bare address that never
        # broke, and a column whose bold header is wider than its cells.
        cases = [
            "# " + "Randor Hotel Fukuoka Tenjin Premium Twin Room Non-Smoking Breakfast Included " * 2 + "\n- a\n- b\n- c\n- d",
            "看這裡\n- https://www.example.com/a/very/long/path/that/never/breaks/" + "x" * 80 + "\n- b\n- c\n- d",
            "比一比\n| 總計總計總計總計總計 | 方案 |\n|---|---|\n| NT$3,200 | ① |\n| NT$1,398 | ② |",
            "比一比\n| NT$3,200,000,000 | NT$1,398,000,000 | NT$9,999,999,999 | NT$8,888,888,888 |\n|---|---|---|---|\n| a | b | c | d |",
        ]
        for text in cases:
            with self.subTest(text=text[:30]):
                _, paths = self.convert(text)
                for path in paths:
                    self.assertTrue(blank_right_margin(path), path)

    def test_a_long_reply_is_split_between_packages(self):
        from PIL import Image
        long_reply = PACKAGES + "\n" + "\n".join(PACKAGES.splitlines()[1:12]).translate(str.maketrans("①②③", "④⑤⑥"))
        _, paths = self.convert(long_reply)
        self.assertGreater(len(paths), 1)
        for path in paths:
            with Image.open(path) as image:
                self.assertLessEqual(image.height, images.MAX_HEIGHT)
        pages = images.layout(images.blocks(long_reply), images._fonts(images.SIZE), images._fonts(images.HEAD_SIZE))
        self.assertTrue(any(getattr(p, "starts_package", False) for _, p in pages))


class WrapTests(unittest.TestCase):
    @unittest.skipUnless(CAN_DRAW, "Pillow or a Chinese font is missing here")
    def test_no_line_starts_with_punctuation(self):
        # 2026-12-04 Telegram test: a wrapped line began with 「，行車要放慢」.
        fonts = images._fonts(images.SIZE)
        text = "騎車或開車前先看天氣，下雨或低溫路面濕滑，行車要放慢。週末車多，國道和景點周邊容易塞車。"
        for width in range(200, 640, 7):
            for line in images.wrap(images.spans(text), width, fonts)[1:]:
                self.assertNotIn(line[0][0][0], images.CLOSING, (width, line[0][0]))


class PluginTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("reply_check_images", REPO / "plugins" / "travel-reply-check" / "__init__.py")
        self.plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.plugin)
        self.plugin.IMAGE_DIR = Path(scratch.new_dir("reply-image-plugin-"))

    def test_only_telegram_replies_become_pictures(self):
        self.assertIsNone(self.plugin.transform_llm_output(response_text=TABLE, session_id="cli", turn_id="t1"))
        if not CAN_DRAW:
            self.skipTest("Pillow or a Chinese font is missing here")
        reply = self.plugin.transform_llm_output(response_text=TABLE, session_id="tg", turn_id="t1", platform="telegram")
        self.assertTrue(media_paths(reply))
        self.assertTrue(all(p.parent == self.plugin.IMAGE_DIR for p in media_paths(reply)))
        self.assertIn("🔗 ① [官網訂房](https://www.example.com/rooms)", reply)

    def test_a_short_telegram_answer_stays_text(self):
        self.assertIsNone(self.plugin.transform_llm_output(response_text=SHORT, session_id="tg2", turn_id="t1",
                                                           platform="telegram"))

    def test_telegram_direct_photo_card_with_inline_url_buttons_returns_no_reply(self):
        from unittest import mock
        with mock.patch.object(self.plugin.images, "send_telegram_photo_card", return_value=True) as mocked:
            reply = self.plugin.transform_llm_output(response_text=PACKAGES, session_id="tg3", turn_id="t1", platform="telegram")
        self.assertEqual(reply, "NO_REPLY")
        mocked.assert_called_once()


class InlineButtonsCardTests(unittest.TestCase):
    SAMPLE_LOCAL = (
        "12/12 週末出遊 2人｜3 個方案，點連結就能訂\n"
        "① 小森林民宿｜雙人房\n"
        "總計 NT$2,100\n"
        "交通：從新北開車前往礁溪\n"
        "📍 [地圖](https://maps.google.com/?q=forest) 🏨 [官網](https://forest.example/rooms) 📞 03-988-0001\n"
        "② 礁溪平價湯旅｜雙人房\n"
        "總計 NT$2,650\n"
        "交通：從新北開車前往礁溪\n"
        "📍 [地圖](https://maps.google.com/?q=cheap1) 🏨 [Booking](https://www.booking.com/hotel/tw/cheap1.html)\n"
        "③ 八里老街｜未列收費景點\n"
        "總計 NT$0\n"
        "交通：從新北開車前往八里\n"
        "📍 [地圖](https://maps.google.com/?q=bali) 🏨 [官網](https://bali.example/info)\n"
    )

    def test_strip_links_for_card_removes_fake_links_and_keeps_phones(self):
        cleaned = images.strip_links_for_card(self.SAMPLE_LOCAL)
        self.assertIn("點下方按鈕就能訂", cleaned)
        self.assertIn("📞 03-988-0001", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertNotIn("[地圖]", cleaned)
        self.assertNotIn("[Booking]", cleaned)

        # Price commas and pipes on the same line as a link must stay intact, and multi-codepoint ✈️ is removed cleanly
        same_line = "② 湯旅｜NT$2,650｜[Booking](https://booking.example/a)\n✈️ [機票訂票](https://flights.example/b)"
        cleaned2 = images.strip_links_for_card(same_line)
        self.assertIn("② 湯旅｜NT$2,650", cleaned2)
        self.assertNotIn("✈", cleaned2)
        self.assertNotIn("NT$2 650", cleaned2)

    def test_inline_buttons_groups_by_package_with_icons_and_deduplicates(self):
        rows = images.inline_buttons(self.SAMPLE_LOCAL)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], [
            {"text": "📍 ① 地圖", "url": "https://maps.google.com/?q=forest"},
            {"text": "🏨 ① 官網", "url": "https://forest.example/rooms"},
        ])
        self.assertEqual(rows[1], [
            {"text": "📍 ② 地圖", "url": "https://maps.google.com/?q=cheap1"},
            {"text": "🏨 ② Booking", "url": "https://www.booking.com/hotel/tw/cheap1.html"},
        ])
        self.assertEqual(rows[2], [
            {"text": "📍 ③ 地圖", "url": "https://maps.google.com/?q=bali"},
            {"text": "🏨 ③ 官網", "url": "https://bali.example/info"},
        ])

    @unittest.skipUnless(CAN_DRAW, "Pillow or a Chinese font is missing here")
    def test_send_telegram_photo_card_reads_env_and_state_db_and_attaches_buttons(self):
        import os
        import sqlite3
        from unittest import mock

        home = Path(scratch.new_dir("reply-card-home-"))
        out_dir = home / "cache" / "reply-images"
        (home / ".env").write_text("TELEGRAM_BOT_TOKEN=123456:TESTTOKEN\n", encoding="utf-8")
        db = sqlite3.connect(str(home / "state.db"))
        db.execute("CREATE TABLE sessions (id TEXT, source TEXT, chat_id TEXT, thread_id TEXT)")
        db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", ("sess_1", "telegram", "998877", "42"))
        db.commit()
        db.close()

        sent = []

        def fake_post(token, chat_id, photo_path, *, thread_id=None, buttons=None, timeout=15):
            sent.append((token, chat_id, thread_id, Path(photo_path).is_file(), buttons))
            return True

        ok = images.send_telegram_photo_card(
            self.SAMPLE_LOCAL, out_dir, session_id="sess_1", home=home, sender=fake_post,
        )
        self.assertTrue(ok)
        self.assertEqual(len(sent), 1)
        token, chat_id, thread_id, exists, buttons = sent[0]
        self.assertEqual((token, chat_id, thread_id, exists), ("123456:TESTTOKEN", "998877", "42", True))
        self.assertEqual(len(buttons), 3)
        self.assertEqual(buttons[0][0]["text"], "📍 ① 地圖")

        # Missing session or missing token cleanly returns False for fallback
        self.assertFalse(images.send_telegram_photo_card(
            self.SAMPLE_LOCAL, out_dir, session_id="missing_sess", home=home, sender=fake_post,
        ))
        no_tok_home = Path(scratch.new_dir("reply-card-notok-"))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)
            self.assertFalse(images.send_telegram_photo_card(
                self.SAMPLE_LOCAL, out_dir, session_id="sess_1", home=no_tok_home, sender=fake_post,
            ))

        # Partial failure on page 2 returns True so the plugin does not duplicate-send page 1 via fallback
        long_reply = "標題\n" + "\n".join(f"- 第 {i} 項說明文字內容較長以確保跨頁顯示" for i in range(45)) + "\n[官網](https://example.com/x)"
        calls = {"n": 0}

        def fail_second(*_a, **_kw):
            calls["n"] += 1
            return calls["n"] == 1

        self.assertTrue(images.send_telegram_photo_card(
            long_reply, out_dir, session_id="sess_1", home=home, sender=fail_second,
        ))
        self.assertEqual(calls["n"], 2)

        # Multi-profile gateway regression (2026-12-08): HERMES_HOME is the root (with its own empty
        # state.db and different .env), while the Telegram session and bot token live under profiles/<name>/.
        root = Path(scratch.new_dir("reply-card-root-"))
        (root / ".env").write_text("TELEGRAM_BOT_TOKEN=WRONG_ROOT_TOKEN\n", encoding="utf-8")
        rdb = sqlite3.connect(str(root / "state.db"))
        rdb.execute("CREATE TABLE sessions (id TEXT, source TEXT, chat_id TEXT, thread_id TEXT)")
        rdb.commit()
        rdb.close()
        prof = root / "profiles" / "travel-commander"
        prof.mkdir(parents=True)
        (prof / ".env").write_text("TELEGRAM_BOT_TOKEN=REAL_PROFILE_TOKEN\n", encoding="utf-8")
        pdb = sqlite3.connect(str(prof / "state.db"))
        pdb.execute("CREATE TABLE sessions (id TEXT, source TEXT, chat_id TEXT, thread_id TEXT)")
        pdb.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", ("sess_mp", "telegram", "5827165596", None))
        pdb.commit()
        pdb.close()

        mp_sent = []
        ok_mp = images.send_telegram_photo_card(
            self.SAMPLE_LOCAL, prof / "cache" / "reply-images",
            session_id="sess_mp", home=root, profile_dir=None,  # also verifies profiles/* auto-discovery
            sender=lambda tok, cid, pic, **kw: (mp_sent.append((tok, cid, kw.get("buttons"))), True)[1],
        )
        self.assertTrue(ok_mp)
        self.assertEqual(len(mp_sent), 1)
        self.assertEqual(mp_sent[0][0], "REAL_PROFILE_TOKEN")
        self.assertEqual(mp_sent[0][1], "5827165596")
        self.assertEqual(len(mp_sent[0][2]), 3)

        # Profile without .env token must NOT fall back to root's different bot token
        prof_notok = root / "profiles" / "other-bot"
        prof_notok.mkdir(parents=True)
        pdb2 = sqlite3.connect(str(prof_notok / "state.db"))
        pdb2.execute("CREATE TABLE sessions (id TEXT, source TEXT, chat_id TEXT, thread_id TEXT)")
        pdb2.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", ("sess_notok", "telegram", "5827165596", None))
        pdb2.commit()
        pdb2.close()
        self.assertFalse(images.send_telegram_photo_card(
            self.SAMPLE_LOCAL, prof_notok / "cache" / "reply-images",
            session_id="sess_notok", home=root, profile_dir=prof_notok, sender=fake_post,
        ))

        # Single-profile mode with token only in env var still works
        env_home = Path(scratch.new_dir("reply-card-envonly-"))
        edb = sqlite3.connect(str(env_home / "state.db"))
        edb.execute("CREATE TABLE sessions (id TEXT, source TEXT, chat_id TEXT, thread_id TEXT)")
        edb.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", ("sess_env", "telegram", "112233", None))
        edb.commit()
        edb.close()
        env_sent = []
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "ENV_ONLY_TOKEN"}, clear=False):
            self.assertTrue(images.send_telegram_photo_card(
                self.SAMPLE_LOCAL, env_home / "cache" / "reply-images",
                session_id="sess_env", home=env_home,
                sender=lambda tok, cid, pic, **kw: (env_sent.append((tok, cid)), True)[1],
            ))
        self.assertEqual(env_sent, [("ENV_ONLY_TOKEN", "112233")])


if __name__ == "__main__":
    unittest.main()
