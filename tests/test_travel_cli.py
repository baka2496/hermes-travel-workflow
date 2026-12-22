"""Behavior tests for the V2 unified travel engine (scripts/travel.py) and setup.py sync-live."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest

import scratch
import setup

REPO = Path(__file__).resolve().parents[1]
TRAVEL = REPO / "scripts" / "travel.py"


def load_travel():
    spec = importlib.util.spec_from_file_location("travel_cli", TRAVEL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAMPLE_FULL_SERVICE = """🏨 *福岡 住宿*
06/05(六)–06/09(三)・4 晚
📊 機票 Google ➖ 一般
✈️ [去 華航 16:40→20:00](https://www.google.com/travel/flights/booking?tfs=abc)
飛 2h20・約 21:15 到飯店
回 華航 11:00→12:30
飛 2h30・08:30 就要離開飯店
來回每人 NT$13,754
去回同一張票・去程連結一次訂

🏷 住宿：都是一般價

1. [MIYUKIHOUSE 1番館](https://www.google.com/travel/search?q=miyuki)
⭐4.5・❔ 房型未確認・📍Kasuga
每晚含稅 NT$1,984
在 [Ikyu](https://www.google.com/travel/search?q=miyuki-ikyu) 訂
4晚 NT$7,936
2人含機票 NT$35,444
每人 NT$17,722

2. [Fukuoka UBL Hotel](https://www.google.com/travel/search?q=ubl)
⭐4.3・雙人房・📍福岡中央區
每晚含稅 NT$1,990
在 [Hotels](https://www.google.com/travel/search?q=ubl-hotels) 訂
4晚 NT$7,960
2人含機票 NT$35,468
每人 NT$17,734

3. [Hotel Hakata Place](https://www.google.com/travel/search?q=hakata)
⭐4.1・雙人房・📍福岡博多區
每晚含稅 NT$1,996
在 [Booking](https://www.google.com/travel/search?q=hakata-booking) 訂
4晚 NT$7,984
2人含機票 NT$35,492
每人 NT$17,746

[看全部住宿](https://www.google.com/travel/search?q=all-hotels)
[在 Google Flights 看全部航班](https://www.google.com/travel/flights?q=all-flights)
"""


SAMPLE_LCC_SEPARATE = """🏨 *大阪 住宿*
05/15(六)–05/19(三)・4 晚
✈️ [去 台灣虎航 06:40→10:15](https://www.tigerairtw.com/out)
[回 台灣虎航 11:20→13:15](https://www.tigerairtw.com/back)
來回每人 NT$9,007
＋托運行李約 NT$1,800（估算）
分開訂兩張票・省 NT$500

1. [FAWN HOTEL](https://www.google.com/travel/search?q=fawn)
⭐4.2・雙人房・📍大阪浪速區
每晚含稅 NT$1,421
在 [Booking](https://www.booking.com/hotel/jp/fawn) 訂
4晚 NT$5,684
2人含機票 NT$27,298
每人 NT$13,649

「含機票」總價＝住宿＋每人機票
有「＋托運行李」那行：廉航行李費已加進去，不要再加
有去回航班、沒有那行：一般航空，票價已含托運行李
寫「這次沒讀到訂票頁」或「沒有符合時段的航班」：
總價沒含托運行李，回報要寫「未含托運行李」
"""


SAMPLE_NO_BOOKING_PAGE = """🏨 *東京 住宿*
07/10(六)–07/14(三)・4 晚
✈️ [東京 來回每人 NT$12,000](https://www.google.com/travel/flights?q=tokyo)
這次沒讀到訂票頁

1. [APA Hotel Shinjuku](https://www.google.com/travel/search?q=apa)
⭐4.0・雙人房・📍新宿
每晚含稅 NT$2,500
在 [Booking](https://www.booking.com/hotel/jp/apa) 訂
4晚 NT$10,000
2人含機票 NT$34,000
每人 NT$17,000
"""


class OverseasTravelTests(unittest.TestCase):
    def run_overseas(self, raw_text, *extra_args, city="福岡", out="2027-06-05", ret="2027-06-09"):
        d = Path(scratch.new_dir("travel-overseas"))
        raw = d / "raw.txt"
        raw.write_text(raw_text, encoding="utf-8")
        res = subprocess.run(
            [sys.executable, str(TRAVEL), "overseas", city, out, ret,
             "--raw-output", str(raw), "--hermes-root", str(d), *extra_args],
            capture_output=True, text=True, encoding="utf-8",
        )
        return res.returncode, res.stdout, res.stderr

    def test_full_service_prefers_confirmed_rooms_and_includes_times_and_links(self):
        rc, out, err = self.run_overseas(SAMPLE_FULL_SERVICE, "--guests", "2", "--budget", "45000")
        self.assertEqual(rc, 0, err)
        self.assertIn("已通過 phone-check.py", err)
        self.assertIn("總計 NT$35,468（預算剩 NT$9,532）", out)
        self.assertIn("華航 2人 NT$27,508（已含托運行李）", out)
        self.assertIn("16:40→20:00", out)
        self.assertIn("11:00→12:30", out)
        self.assertIn("[機票訂票連結](https://www.google.com/travel/flights/booking?tfs=abc)", out)
        self.assertIn("Fukuoka UBL Hotel（雙人房）", out)
        self.assertIn("[Hotels](https://www.google.com/travel/search?q=ubl-hotels)", out)
        self.assertIn("Hotel Hakata Place（雙人房）", out)
        self.assertIn("[Booking](https://www.google.com/travel/search?q=hakata-booking)", out)
        # MIYUKIHOUSE (room unconfirmed) should NOT beat confirmed hotels for top 2
        self.assertNotIn("MIYUKIHOUSE", out)

    def test_no_budget_passed_omits_budget_wording(self):
        rc, out, err = self.run_overseas(SAMPLE_FULL_SERVICE, "--guests", "2")
        self.assertEqual(rc, 0, err)
        self.assertIn("總計 NT$35,468", out)
        self.assertNotIn("預算", out)

    def test_over_budget_states_exact_overage(self):
        rc, out, err = self.run_overseas(SAMPLE_FULL_SERVICE, "--guests", "2", "--budget", "30000")
        self.assertEqual(rc, 0, err)
        self.assertIn("超出預算 NT$5,468", out)

    def test_lcc_separate_tickets_links_both_legs_and_marks_baggage_estimated(self):
        # Includes real PLAN_TOTAL_NOTE footer: must NOT trigger 未含托運行李 or drop bag estimate!
        rc, out, err = self.run_overseas(
            SAMPLE_LCC_SEPARATE, "--guests", "2", "--budget", "45000",
            city="大阪", out="2027-05-15", ret="2027-05-19",
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("含估算托運行李", out)
        self.assertNotIn("未含托運行李", out)
        # 2 * (9007 + 1800) = 21,614; 21,614 + 5,684 = 27,298
        self.assertIn("2人 NT$21,614", out)
        self.assertIn("[去程機票](https://www.tigerairtw.com/out)", out)
        self.assertIn("[回程機票](https://www.tigerairtw.com/back)", out)
        self.assertIn("FAWN HOTEL（雙人房）", out)

    def test_no_booking_page_marks_baggage_excluded(self):
        rc, out, err = self.run_overseas(
            SAMPLE_NO_BOOKING_PAGE, "--guests", "2",
            city="東京", out="2027-07-10", ret="2027-07-14",
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("未含托運行李", out)
        self.assertIn("[看航班](https://www.google.com/travel/flights?q=tokyo)", out)

    def test_rate_limit_and_no_flights_report_unconfirmed_honestly(self):
        rc, out, _ = self.run_overseas("Google 暫時限流：每個查詢都回 Oops")
        self.assertEqual(rc, 0)
        self.assertIn("未確認", out)
        self.assertIn("限流", out)
        self.assertNotIn("開賣", out)

        rc, out, _ = self.run_overseas("這次沒讀到航班，可以稍後再試")
        self.assertEqual(rc, 0)
        self.assertIn("未確認", out)
        self.assertNotIn("開賣", out)

    def test_different_airlines_unknown_room_and_no_stay_total_estimation(self):
        raw = """🏨 *大阪 住宿*
05/15(六)–05/19(三)・4 晚
✈️ [去 台灣虎航 06:40→10:15](https://www.tigerairtw.com/out)
[回 樂桃 11:20→13:15](https://www.flypeach.com/back)
來回每人 NT$9,000
＋托運行李約 NT$1,800（估算）

1. [Mystery Hotel](https://www.google.com/travel/search?q=mystery)
⭐4.2・📍大阪
每晚含稅 NT$2,000
在 [Booking](https://www.booking.com/hotel/jp/mystery) 訂
"""
        rc, out, err = self.run_overseas(raw, "--guests", "2", city="大阪", out="2027-05-15", ret="2027-05-19")
        self.assertEqual(rc, 0, err)
        self.assertIn("台灣虎航／樂桃", out)
        self.assertIn("去 05/15 台灣虎航 06:40→10:15", out)
        self.assertIn("回 05/19 樂桃 11:20→13:15", out)
        self.assertIn("Mystery Hotel（房型未確認）", out)
        # Must NOT fabricate 4晚 NT$8,000 when scanner only printed nightly rate
        self.assertNotIn("NT$8,000", out)
        self.assertIn("每晚 NT$2,000", out)

    def test_show_unconfirmed_false_drops_unconfirmed_hotels_and_ignores_non_twd_budget(self):
        d = Path(scratch.new_dir("travel-overseas-unconf"))
        shared = d / "shared" / "travel-workflow"
        shared.mkdir(parents=True)
        (shared / "preferences.json").write_text(json.dumps({
            "show_unconfirmed": False,
            "budget": {"amount": 50000, "currency": "JPY", "scope": "entire_trip", "quote": "5萬日圓"},
        }, ensure_ascii=False), encoding="utf-8")
        raw = d / "raw.txt"
        raw.write_text(SAMPLE_FULL_SERVICE, encoding="utf-8")
        res = subprocess.run(
            [sys.executable, str(TRAVEL), "overseas", "福岡", "2027-06-05", "2027-06-09",
             "--guests", "2", "--raw-output", str(raw), "--hermes-root", str(d)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("MIYUKIHOUSE", res.stdout)
        self.assertNotIn("預算", res.stdout)  # JPY budget must not be treated as TWD

    def test_clean_booking_url_unwraps_google_clk_and_strips_tracking_bloat(self):
        travel = load_travel()
        google_clk = (
            "https://www.google.com/travel/lodging/clk?pc=" + "A" * 220
            + "&pcurl=https%3A%2F%2Fwww.booking.com%2Fsearchresults.en.html%3Fdest_id%3D1688307"
            + "%26highlighted_hotels%3D1688307%26checkin%3D2027-06-12%26checkout%3D2027-06-16"
            + "%26group_adults%3D2%26group_children%3D1%26age%3D6%26selected_currency%3DTWD%26ext_price_total%3D7162.75%26xfc%3DTWD"
        )
        cleaned_hotel = travel.clean_booking_url(google_clk)
        self.assertTrue(cleaned_hotel.startswith("https://www.booking.com/searchresults.en.html?"))
        self.assertIn("highlighted_hotels=1688307", cleaned_hotel)
        self.assertIn("checkin=2027-06-12", cleaned_hotel)
        self.assertIn("group_children=1", cleaned_hotel)
        self.assertIn("age=6", cleaned_hotel)
        self.assertNotIn("ext_price_total", cleaned_hotel)
        self.assertLess(len(cleaned_hotel), 200)

        airline_url = (
            "https://booking.tigerairtw.com/?type=single&outbound=KIX-TPE&departureDate=2027-06-16"
            "&adult=2&utm_source=GoogleFlights&gclid=" + "B" * 160 + "&gclsrc=gf"
        )
        cleaned_flight = travel.clean_booking_url(airline_url)
        self.assertIn("outbound=KIX-TPE", cleaned_flight)
        self.assertIn("departureDate=2027-06-16", cleaned_flight)
        self.assertNotIn("gclid", cleaned_flight)
        self.assertNotIn("utm_source", cleaned_flight)

    def test_overseas_rejects_wrong_country_taiwan_hotels_and_shows_area(self):
        """Regression (2026-11-28 live Osaka #11273): Taipei hotels from Google IP fallback must be rejected."""
        raw = """✈️ [去 泰國獅航 08:55→12:30](https://search.lionairthai.com/SL/Flight.aspx?aid=207)
[回 台灣虎航 11:15→13:10](https://booking.tigerairtw.com/?type=single)
來回每人 NT$9,286
＋托運行李約 NT$2,000（估算）
分開訂兩張票

1. [Yi Su Hotel](https://www.google.com/travel/search?q=hotels+in+Osaka+Yi+Su+Hotel)
⭐3.6・雙人房・📍位置未確認
每晚含稅 NT$1,791
在 [Booking](https://www.google.com/travel/lodging/clk?pc=x&pcurl=https://www.booking.com/searchresults.en.html?dest_id%3D1688307%26xfc%3DTWD%26selected_currency%3DTWD) 訂
4晚 NT$7,164
2人含機票 NT$29,736

2. [Art'otel Ximending TAIPEI](https://www.google.com/travel/search?q=hotels+in+Osaka+Art)
⭐4.0・雙人房・📍位置未確認
每晚含稅 NT$1,800
在 [Booking](https://www.booking.com/hotel/tw/artotel-ximending.html) 訂
4晚 NT$7,200
2人含機票 NT$29,772

3. [Y's Hotel Shin-Osaka](https://www.google.com/travel/search?q=hotels+in+Osaka+Ys)
⭐4.1・雙人房・📍大阪淀川區
每晚含稅 NT$1,828
在 [Booking](https://www.google.com/travel/lodging/clk?pc=x&pcurl=https://www.booking.com/searchresults.en.html?dest_id%3D2361401%26xfc%3DJPY%26selected_currency%3DTWD) 訂
4晚 NT$7,312
2人含機票 NT$29,884

4. [APA Hotel Osaka Higobashi Ekimae](https://www.google.com/travel/search?q=hotels+in+Osaka+APA)
⭐4.1・雙人房・📍大阪西區
每晚含稅 NT$1,954
在 [Booking](https://www.google.com/travel/lodging/clk?pc=x&pcurl=https://www.booking.com/searchresults.en.html?dest_id%3D359485%26xfc%3DJPY%26selected_currency%3DTWD) 訂
4晚 NT$7,816
2人含機票 NT$30,388

[看全部住宿](https://www.google.com/travel/search?q=cheap+3+star+hotels+in+Osaka)
"""
        rc, out, err = self.run_overseas(
            raw, "--guests", "2", "--budget", "45000",
            city="大阪", out="2027-06-12", ret="2027-06-16",
        )
        self.assertEqual(rc, 0, err)
        self.assertNotIn("Yi Su Hotel", out)
        self.assertNotIn("Ximending", out)
        self.assertIn("Y's Hotel Shin-Osaka", out)
        self.assertIn("大阪淀川區", out)
        self.assertIn("APA Hotel Osaka Higobashi Ekimae", out)
        self.assertIn("大阪西區", out)
        self.assertIn("總計 NT$29,884（預算剩 NT$15,116）", out)

        # Regression: Tokyo 台東區 (Taito-ku) and 板橋 (Itabashi) hotels must NEVER be dropped as Taiwan!
        tokyo_raw = """✈️ [去 中華航空 09:00→13:15](https://www.google.com/travel/flights)
回 中華航空 14:30→17:10
來回每人 NT$12,000

1. [APA Hotel Asakusa](https://www.google.com/travel/search?q=hotels+in+Tokyo+APA)
⭐4.1・雙人房・📍台東區
每晚含稅 NT$2,000
在 [Booking](https://www.booking.com/hotel/jp/apa-asakusa.html) 訂
4晚 NT$8,000
2人含機票 NT$32,000

2. [東横INN板橋駅前](https://www.google.com/travel/search?q=hotels+in+Tokyo+Toyoko)
⭐4.0・雙人房・📍板橋區
每晚含稅 NT$2,100
在 [Booking](https://www.booking.com/hotel/jp/toyoko-itabashi.html) 訂
4晚 NT$8,400
2人含機票 NT$32,400
"""
        rc_tk, out_tk, err_tk = self.run_overseas(
            tokyo_raw, "--guests", "2", "--budget", "45000",
            city="東京", out="2027-06-12", ret="2027-06-16",
        )
        self.assertEqual(rc_tk, 0, err_tk)
        self.assertIn("APA Hotel Asakusa", out_tk)
        self.assertIn("台東區", out_tk)
        self.assertIn("東横INN板橋駅前", out_tk)
        self.assertIn("板橋區", out_tk)

    def test_four_guests_scaling_and_season_weekend_and_subitem_filtering(self):
        travel = load_travel()
        # Per-person ticket scales with 4 guests
        label, unit, qty = travel.select_best_price_line(["全票：200元 / 每人"], nights=0, guests=4)
        self.assertEqual((unit, qty), (200, 4))
        # Overnight 2 nights for 4 guests in a 2-person room needs 2 rooms x 2 nights = 4 room-nights
        label, unit, qty = travel.select_best_price_line(["標準雙人房：3000元"], nights=2, guests=4)
        self.assertEqual((unit, qty), (3000, 4))
        # 4 guests in a 4-person family room needs only 1 room x 2 nights = 2 room-nights
        label, unit, qty = travel.select_best_price_line(["溫馨四人房：4800元"], nights=2, guests=4)
        self.assertEqual((unit, qty), (4800, 2))
        # Day-trip bathhouse capacity: 家庭湯屋 fits 4 (1 room), 雙人湯屋 for 4 guests needs 2 rooms
        label, unit, qty = travel.select_best_price_line(["家庭湯屋：800元 / 60分鐘"], nights=0, guests=4)
        self.assertEqual((unit, qty), (800, 1))
        label, unit, qty = travel.select_best_price_line(["雙人湯屋：800元 / 60分鐘"], nights=0, guests=4)
        self.assertEqual((unit, qty), (800, 2))
        # Room/bathhouse lines with 贈送/套餐 must NOT be dropped; standalone meal sub-items and bus fares ARE dropped
        label, unit, qty = travel.select_best_price_line(
            ["交通指南｜車資：每人 NT$15／單程", "饗湯專案｜1.享用經典套餐$980元2客", "雙人房 $3,200 贈送早餐"],
            nights=1, guests=2,
        )
        self.assertEqual((unit, qty), (3200, 1))
        # 非假日 must be treated as 平日, NEVER as 假日
        label, unit, qty = travel.select_best_price_line(
            ["雙人房 非假日$2,000", "雙人房 假日$2,800"], nights=1, guests=2, is_weekend=True
        )
        self.assertEqual((unit, qty), (2800, 1))
        self.assertEqual(travel._price_for_day_type("雙人湯屋 非假日$1,200 假日$1,600", True), 1600)
        self.assertEqual(travel._price_for_day_type("雙人湯屋 非假日$1,200 假日$1,600", False), 1200)
        # Season check: ONLY filter by explicit month/date ranges (never guess winter=peak for all venues!)
        chunho_lines = ["價位資訊｜夏季 (5-9月)：599元 / 60分鐘", "價位資訊｜冬季 (10-4月)：699元 / 60分鐘"]
        self.assertEqual(travel.select_best_price_line(chunho_lines, nights=0, guests=2, month=7)[1], 599)
        self.assertEqual(travel.select_best_price_line(chunho_lines, nights=0, guests=2, month=11)[1], 699)
        beach_lines = ["海景雙人房 旺季 (6-9月)：$2,000", "海景雙人房 淡季 (10-5月)：$1,200"]
        self.assertEqual(travel.select_best_price_line(beach_lines, nights=1, guests=2, month=7)[1], 2000)
        # Expired promo date range is skipped when trip_date is past end date
        promo_lines = [
            "超時泡湯優惠~2025/4/1-2025/10/31止｜套房泡湯$2,000",
            "溪景湯屋｜假日特價 $800 / 1小時",
        ]
        self.assertEqual(travel.select_best_price_line(promo_lines, nights=0, guests=2, trip_date="2026-12-06")[1], 800)
        # Un-dated ambiguous 淡季/旺季 without explicit month ranges must NOT be guessed
        sweetme_lines = [
            "饗湯專案｜淡季平假日$2,400元",
            "饗湯專案｜旺季平日$2,600元、假日$3,000元",
            "饗湯專案｜1.享用經典套餐$980元2客",
        ]
        self.assertIsNone(travel.select_best_price_line(sweetme_lines, nights=0, guests=2, is_weekend=True, month=11))
        # Section heading like '平假日定義' must not mask '/ 平日' or replace room label '山景溫泉湯屋'
        spring_spa_lines = [
            "平假日定義｜山景溫泉湯屋：$1600 / 平日",
            "平假日定義｜山景溫泉湯屋：$2000 / 假日",
            "溫泉房型｜加床成人：NT$ 1,000 / 假日",
        ]
        label, unit, qty = travel.select_best_price_line(spring_spa_lines, nights=0, guests=2, is_weekend=True)
        self.assertEqual((label, unit, qty), ("山景溫泉湯屋", 2000, 1))
        # Spaced '平 日' / '假 日' (WaterHouse) must pick 假日 on weekends, and 加收 surcharges must be skipped
        waterhouse_lines = ["定 價 $2500", "平 日 $ 1980", "假 日 $ 2280", "*加人400元/人。", "兒童每位加收NT$300元"]
        self.assertEqual(travel.select_best_price_line(waterhouse_lines, nights=0, guests=2, is_weekend=True)[1], 2280)
        self.assertEqual(travel.select_best_price_line(waterhouse_lines, nights=0, guests=2, is_weekend=False)[1], 1980)
        # Overnight stay (nights=1) must NEVER quote a day-trip bathhouse/hourly room, blanket/bed-split fee, or <NT$600 add-on
        self.assertIsNone(travel.select_best_price_line([
            "雙人湯屋：NT$400 / 60分鐘",
            "雙人雅緻湯屋：NT$900",
            "豪華套房：NT$1,200 / 1小時",
            "預約政策｜價格：假日NT$1,800",
            "原價199，住宿客人優惠價160元。",
            "全館設置為雙人房、三人房｜▶拆床服務費 $300/床、加單人被 $200/件。",
            "雙人房 NT$599",
        ], nights=1, guests=2))
        self.assertEqual(travel.select_best_price_line(["雙人房 NT$600"], nights=1, guests=2)[1], 600)
        # Room lines noting 服務費另計 / 另加服務費 / 免費停車 must NOT be filtered out as noise
        self.assertEqual(travel.select_best_price_line(["雙人房 NT$3,200（服務費另計）"], nights=1, guests=2)[1], 3200)
        self.assertEqual(travel.select_best_price_line(["豪華客房 NT$4,500 另加一成服務費"], nights=1, guests=2)[1], 4500)
        self.assertEqual(travel.select_best_price_line(["雙人房 NT$3,600 含早餐、免費停車"], nights=1, guests=2)[1], 3600)
        self.assertIsNone(travel.select_best_price_line(["小客車停車費：100元/次"], nights=0, guests=2))
        # Public bath / ticket without '/人' still multiplies by guests; full-width '～' month range works
        self.assertEqual(travel.select_best_price_line(["大眾池 NT$300"], nights=0, guests=4)[1:], (300, 4))
        self.assertEqual(
            travel.select_best_price_line(["夏季 5月～9月：599元 / 60分鐘", "冬季 10月～4月：699元 / 60分鐘"], nights=0, guests=2, month=7)[1],
            599,
        )
        # Legacy owner_quoted_budget without currency/scope still works for TWD; JPY (even without currency) is rejected
        self.assertEqual(travel.owner_quoted_budget({"budget": {"amount": 2000, "quote": "預算2000"}}), 2000)
        self.assertIsNone(travel.owner_quoted_budget({"budget": {"amount": 50000, "quote": "預算5萬日圓"}}))
        self.assertIsNone(travel.owner_quoted_budget({"budget": {"amount": 50000, "currency": "JPY", "quote": "5萬日圓"}}))

    def test_calendar_conflict_filtering_and_passthrough_kind_normalization(self):
        travel = load_travel()
        from unittest import mock

        root = Path(scratch.new_dir("cal-check"))
        cal_dir = root / "shared" / "annual-schedule"
        cal_dir.mkdir(parents=True)
        (cal_dir / "calendar.json").write_text("[]", encoding="utf-8")
        fake_out = "12/06–12/06 行事曆：\n• 12/06 10:00 非常非常長的一場跨部門重要會議與專案討論報告\n"
        with mock.patch.object(travel.subprocess, "run") as mrun:
            mrun.return_value = mock.Mock(returncode=0, stdout=fake_out)
            note = travel.check_calendar_conflict("2026-12-06", "2026-12-06", root)
        self.assertIsNotNone(note)
        self.assertNotIn("行事曆：", note)
        self.assertFalse(note.startswith("•"))
        self.assertTrue(note.endswith("…"))
        self.assertLessEqual(len(note), 23)

        with mock.patch.object(travel.subprocess, "run") as mrun:
            mrun.return_value = mock.Mock(returncode=0)
            travel.run_passthrough("add-place", ["--name", "測試湯屋", "--kind", "泡湯"])
            cmd1 = mrun.call_args[0][0]
            self.assertIn("溫泉", cmd1)
            self.assertNotIn("泡湯", cmd1)
            travel.run_passthrough("add-place", ["--name", "測試湯屋", "--kind=泡湯"])
            cmd2 = mrun.call_args[0][0]
            self.assertIn("--kind=溫泉", cmd2)

    def test_profile_hermes_home_resolves_shared_root(self):
        travel = load_travel()
        import os
        old = os.environ.get("HERMES_HOME")
        try:
            fake_profile = Path("fake") / "hermes" / "profiles" / "project-manager"
            os.environ["HERMES_HOME"] = str(fake_profile)
            self.assertEqual(travel.default_hermes_root(), Path("fake") / "hermes")
        finally:
            if old is None:
                os.environ.pop("HERMES_HOME", None)
            else:
                os.environ["HERMES_HOME"] = old


class LocalTravelTests(unittest.TestCase):
    def test_local_builds_three_packages_with_owner_transport_and_no_disqualified(self):
        d = Path(scratch.new_dir("travel-local"))
        shared = d / "shared" / "travel-workflow"
        shared.mkdir(parents=True)
        prefs = {
            "origin": "新北市新莊區（輔大一帶）",
            "public_transit": False,
            "traveler_count": 2,
            "show_unconfirmed": False,
            "interests": ["溫泉", "自然步道、看風景"],
            "hot_spring_stay": {"disqualified": ["三光礁溪溫泉旅館（無房內浴池）"]},
        }
        (shared / "preferences.json").write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
        html = d / "sample.html"
        html.write_text(
            "<html><head><title>範例溫泉</title></head><body>"
            "<h1>雙人湯屋</h1><p>雙人湯屋 60分鐘 NT$600</p>"
            "</body></html>",
            encoding="utf-8",
        )
        places = {
            "schema_version": 1,
            "places": [
                {"name": "甲溫泉", "area": "礁溪", "kind": "溫泉",
                 "official": "https://a.example/bath", "price_page": "https://a.example/bath",
                 "phone": "", "prices": ["雙人湯屋 NT$600"], "free": False,
                 "checked_at": "2026-11-27", "status": "ok"},
                {"name": "乙溫泉", "area": "礁溪", "kind": "溫泉",
                 "official": "https://b.example/bath", "price_page": "https://b.example/bath",
                 "phone": "", "prices": ["雙人湯屋 NT$600"], "free": False,
                 "checked_at": "2026-11-27", "status": "ok"},
                {"name": "丙溫泉", "area": "礁溪", "kind": "溫泉",
                 "official": "https://c.example/bath", "price_page": "https://c.example/bath",
                 "phone": "", "prices": ["雙人湯屋 NT$600"], "free": False,
                 "checked_at": "2026-11-27", "status": "ok"},
            ],
        }
        (shared / "places.json").write_text(json.dumps(places, ensure_ascii=False), encoding="utf-8")
        (shared / "recommended.json").write_text("[]", encoding="utf-8")

        res = subprocess.run(
            [sys.executable, str(TRAVEL), "local", "--area", "礁溪", "--kind", "泡湯",
             "--date", "2026-12-05", "--budget", "2000",
             "--hermes-root", str(d), "--html-file", str(html)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("已通過 phone-check.py", res.stderr)
        for name in ("甲溫泉", "乙溫泉", "丙溫泉"):
            self.assertIn(name, res.stdout)
        self.assertIn("① ", res.stdout)
        self.assertIn("② ", res.stdout)
        self.assertIn("③ ", res.stdout)
        self.assertIn("開車／騎車前往礁溪", res.stdout)
        self.assertNotIn("大眾運輸", res.stdout)
        self.assertIn("總計 NT$600，預算剩 NT$1,400", res.stdout)
        # Also verify travel.py local works when ONLY places.db exists (no places.json)
        (shared / "places.json").unlink()
        self.assertTrue((shared / "places.db").exists())
        (shared / "recommended.json").write_text("[]", encoding="utf-8")
        res_db_only = subprocess.run(
            [sys.executable, str(TRAVEL), "local", "--area", "礁溪", "--kind", "泡湯",
             "--date", "2026-12-05", "--budget", "2000",
             "--hermes-root", str(d), "--html-file", str(html)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_db_only.returncode, 0, res_db_only.stderr)
        self.assertIn("甲溫泉", res_db_only.stdout)
        self.assertIn("總計 NT$600，預算剩 NT$1,400", res_db_only.stdout)

    def test_local_three_packages_with_calendar_conflict_still_passes_phone_check(self):
        from unittest import mock
        travel = load_travel()
        phone_check = travel.load_module("phone_check", "phone-check.py")
        d = Path(scratch.new_dir("travel-local-cal"))
        shared = d / "shared" / "travel-workflow"
        shared.mkdir(parents=True)
        (shared / "preferences.json").write_text(json.dumps({"traveler_count": 2}), encoding="utf-8")
        html = d / "sample.html"
        html.write_text(
            "<html><head><title>範例溫泉</title></head><body><h1>雙人湯屋</h1><p>雙人湯屋 60分鐘 NT$600</p></body></html>",
            encoding="utf-8",
        )
        places = {
            "schema_version": 1,
            "places": [
                {"name": n, "area": "礁溪", "kind": "溫泉",
                 "official": f"https://{k}.example/bath", "price_page": f"https://{k}.example/bath",
                 "phone": "", "prices": ["雙人湯屋 NT$600"], "free": False, "checked_at": "2026-11-27", "status": "ok"}
                for n, k in [("甲溫泉", "a"), ("乙溫泉", "b"), ("丙溫泉", "c")]
            ],
        }
        (shared / "places.json").write_text(json.dumps(places, ensure_ascii=False), encoding="utf-8")
        (shared / "recommended.json").write_text("[]", encoding="utf-8")

        import io
        buf = io.StringIO()
        with mock.patch.object(travel, "check_calendar_conflict", return_value="12/05 14:00 牙醫預約"), \
             mock.patch.object(sys, "stdout", buf):
            rc = travel.main([
                "local", "--area", "礁溪", "--kind", "溫泉", "--date", "2026-12-05",
                "--hermes-root", str(d), "--html-file", str(html),
            ])
        self.assertEqual(rc, 0)
        out = buf.getvalue().strip()
        self.assertIn("⚠️ 行事曆", out)
        self.assertEqual(phone_check.check(out)["problems"], [])


class SyncLiveTests(unittest.TestCase):
    def test_sync_live_deploys_only_existing_plugins_backs_up_and_keeps_state(self):
        root = Path(scratch.new_dir("sync-live"))
        for prof in ("project-manager", "trip", "us-market"):
            (root / "profiles" / prof).mkdir(parents=True)
        # Only project-manager already has travel-reply-check installed
        pm_plugin = root / "profiles/project-manager/plugins/travel-reply-check"
        pm_plugin.mkdir(parents=True)
        (pm_plugin / "__init__.py").write_text("# old plugin\n", encoding="utf-8")
        (root / "profiles/trip/SOUL.head.md").write_text(
            "# Trip\n{{INCLUDE:roles/_shared/trip-telegram.md}}\n", encoding="utf-8"
        )
        (root / "profiles/project-manager/SOUL.head.md").write_text(
            "# PM\n{{INCLUDE:roles/_shared/commander-cards.md}}\n", encoding="utf-8"
        )
        shared = root / "shared/travel-workflow"
        shared.mkdir(parents=True)
        user_prefs = '{"budget": null, "custom": true}\n'
        (shared / "preferences.json").write_text(user_prefs, encoding="utf-8")

        rc = setup.sync_live(root, python="C:/py/python.exe", stamp="20261127T120000")
        self.assertEqual(rc, 0)
        self.assertTrue((shared / "travel.py").is_file())
        self.assertTrue((pm_plugin / "__init__.py").is_file())
        # Old plugin file was backed up before overwrite
        self.assertTrue((pm_plugin / "__init__.py.before-sync-20261127T120000").is_file())
        # us-market had no travel-reply-check plugin, so sync-live did NOT inject one
        self.assertFalse((root / "profiles/us-market/plugins/travel-reply-check").exists())
        self.assertTrue((root / "profiles/trip/SOUL.md").is_file())
        self.assertIn("travel.py overseas", (root / "profiles/project-manager/SOUL.md").read_text(encoding="utf-8"))
        # User state is untouched
        self.assertEqual((shared / "preferences.json").read_text(encoding="utf-8"), user_prefs)

    def test_sync_live_reaches_the_commander_under_its_new_name(self):
        root = Path(scratch.new_dir("sync-live-renamed"))
        home = root / "profiles/travel-commander"
        (home / "plugins/travel-reply-check").mkdir(parents=True)
        (root / "profiles/trip").mkdir()
        for path in (home, root / "profiles/trip"):
            (path / "SOUL.head.md").write_text("# 自己的規則\n", encoding="utf-8")
        self.assertEqual(setup.sync_live(root, python="C:/py/python.exe", stamp="20261222T120000"), 0)
        for name in ("scripts/travel-scout.py", "scripts/travel-alerts.py", "plugins/travel-reply-check/__init__.py", "SOUL.md"):
            self.assertTrue((home / name).is_file(), name)

    def test_sync_live_propagates_missing_soul_head_error(self):
        root = Path(scratch.new_dir("sync-live-err"))
        (root / "profiles/trip").mkdir(parents=True)
        rc = setup.sync_live(root, python="C:/py/python.exe", stamp="20261127T120001")
        self.assertEqual(rc, 1)


class ReplyCheckTravelIntegrationTests(unittest.TestCase):
    def test_plugin_preserves_travel_py_output_with_json_escaped_quotes_and_ignores_check(self):
        import os
        import sqlite3
        spec = importlib.util.spec_from_file_location("reply_check", REPO / "plugins/travel-reply-check/__init__.py")
        plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plugin)

        # JSON-escaped quotes inside Hermes tool_calls arguments (1 or 3 backslashes)
        escaped_overseas = json.dumps({"command": '"C:/py/python.exe" "C:/h/shared/travel-workflow/travel.py" overseas 東京 2027-07-10 2027-07-14'})
        escaped_local = json.dumps({"command": '"C:/py/python.exe" "C:/h/shared/travel-workflow/travel.py" local --area 礁溪'})
        double_escaped = json.dumps(escaped_overseas)
        escaped_check = json.dumps({"command": '"C:/py/python.exe" "C:/h/shared/travel-workflow/travel.py" check --text "local trip"'})
        self.assertTrue(plugin.TRAVEL_PLAN_SUBCMD.search(escaped_overseas))
        self.assertTrue(plugin.TRAVEL_PLAN_SUBCMD.search(double_escaped))
        self.assertTrue(plugin.TRAVEL_LOCAL_SUBCMD.search(escaped_local))
        self.assertTrue(plugin.TRAVEL_LOCAL_SUBCMD.search(json.dumps(escaped_local)))
        self.assertFalse(plugin.TRAVEL_LOCAL_SUBCMD.search(escaped_check))
        self.assertTrue(plugin.RESEARCH.search(escaped_local))
        self.assertTrue(plugin.RESEARCH.search(double_escaped))
        self.assertFalse(plugin.TRAVEL_PLAN_SUBCMD.search(escaped_check))
        self.assertFalse(plugin.RESEARCH.search(escaped_check))

        root = Path(scratch.new_dir("reply-check-travel"))
        shared = root / "shared/travel-workflow"
        shared.mkdir(parents=True)
        (shared / "preferences.json").write_text(json.dumps({"show_unconfirmed": False}), encoding="utf-8")
        db_path = root / "state.db"
        con = sqlite3.connect(db_path)
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL)")
        # Explicit rate-limit/unconfirmed status from travel.py overseas must not be stripped to an empty header
        card = "07/10–07/14 東京 5天4夜（2人）\n機票與住宿：這次沒讀到價格（Google 暫時限流），未確認。"
        tc = json.dumps([{"id": "c1", "function": {"name": "terminal", "arguments": escaped_overseas}}])
        con.execute("INSERT INTO messages VALUES (1, 's1', 'user', '查東京', NULL, NULL, NULL, 1)")
        con.execute("INSERT INTO messages VALUES (2, 's1', 'assistant', '', NULL, ?, NULL, 2)", (tc,))
        con.execute("INSERT INTO messages VALUES (3, 's1', 'tool', ?, 'c1', NULL, 'terminal', 3)", (json.dumps({"output": card}),))
        # Negative control session without travel.py output
        con.execute("INSERT INTO messages VALUES (4, 's2', 'user', '查東京', NULL, NULL, NULL, 4)")
        con.commit()
        con.close()

        old = os.environ.get("HERMES_HOME")
        try:
            os.environ["HERMES_HOME"] = str(root)
            out = plugin.transform_llm_output(response_text=card, session_id="s1", turn_id="t1")
            self.assertIsNone(out)
            # Negative control: same unconfirmed line NOT from travel.py IS stripped when show_unconfirmed=False
            stripped = plugin.transform_llm_output(response_text=card, session_id="s2", turn_id="t2")
            self.assertIsNotNone(stripped)
            self.assertNotIn("未確認", stripped)

            # Chronological order: an earlier travel.py overseas must NOT shadow a newer format-plan.py run
            con = sqlite3.connect(db_path)
            fp_args = json.dumps({"command": '"C:/py/python.exe" "C:/h/shared/travel-workflow/format-plan.py" --package'})
            fp_tc = json.dumps([{"id": "c2", "function": {"name": "terminal", "arguments": fp_args}}])
            local_reply = "12/05 泡湯 2人｜3 個方案，點連結就能訂\n① 甲溫泉\n總計 NT$300，預算剩 NT$1,700\n📍 [地圖](https://a)"
            con.execute("INSERT INTO messages VALUES (5, 's1', 'user', '改查泡湯 預算 2000', NULL, NULL, NULL, 5)")
            con.execute("INSERT INTO messages VALUES (6, 's1', 'assistant', '', NULL, ?, NULL, 6)", (fp_tc,))
            con.execute("INSERT INTO messages VALUES (7, 's1', 'tool', ?, 'c2', NULL, 'terminal', 7)", (json.dumps({"output": local_reply}),))
            con.commit()
            con.close()
            after = plugin.transform_llm_output(response_text=local_reply, session_id="s1", turn_id="t3")
            final_text = local_reply if after is None else after
            self.assertIn("總計 NT$300", final_text)
            self.assertIn("預算剩 NT$1,700", final_text)

            # Regression (2026-11-27 live Osaka 11233): pruned stub with same tool_call_id & non-terminal tool_call
            # mentioning 'travel.py overseas' must NEVER shadow the original unpruned terminal output.
            con = sqlite3.connect(db_path)
            ov_args = json.dumps({"command": '"C:/py/python.exe" "C:/h/shared/travel-workflow/travel.py" overseas 大阪 2027-06-12 2027-06-16 --guests 2 --budget 45000'})
            ov_tc = json.dumps([{"id": "c_ov", "function": {"name": "terminal", "arguments": ov_args}}])
            ov_card = (
                "06/12–06/16 大阪 5天4夜（2人）\n"
                "總計 NT$29,736（預算剩 NT$15,264）\n"
                "✈️ 泰國獅航／台灣虎航 2人 NT$22,572（含估算托運行李）\n"
                "🏨 ① Yi Su Hotel（雙人房）\n"
                "• 4晚 NT$7,164｜⭐3.6｜[Booking](https://www.booking.com/hotel/jp/yi-su-hotel.html)"
            )
            pruned_stub = '[terminal] ran "travel.py overseas..." -> exit 0, 13 lines output — full result: ~/cache/pruned/x.txt'
            review_tc = json.dumps([{"id": "c_rev", "function": {"name": "tool_call", "arguments": json.dumps({"calls": [{"name": "agent_preferences", "arguments": {"action": "review", "note": "travel.py overseas"}}]})}}])
            con.execute("INSERT INTO messages VALUES (8, 's3', 'user', '查大阪 預算45000', NULL, NULL, NULL, 8)")
            con.execute("INSERT INTO messages VALUES (9, 's3', 'assistant', '', NULL, ?, NULL, 9)", (ov_tc,))
            con.execute("INSERT INTO messages VALUES (10, 's3', 'tool', ?, 'c_ov', NULL, 'terminal', 10)", (json.dumps({"output": ov_card}),))
            # Proactive pruning appends a short stub with the same tool_call_id
            con.execute("INSERT INTO messages VALUES (11, 's3', 'tool', ?, 'c_ov', NULL, 'terminal', 11)", (pruned_stub,))
            # Non-terminal review tool mentions 'travel.py overseas' in its args
            con.execute("INSERT INTO messages VALUES (12, 's3', 'assistant', '', NULL, ?, NULL, 12)", (review_tc,))
            con.execute("INSERT INTO messages VALUES (13, 's3', 'tool', '{\"accepted\": true}', 'c_rev', NULL, 'agent_preferences', 13)")
            con.commit()
            con.close()
            after_ov = plugin.transform_llm_output(response_text=ov_card, session_id="s3", turn_id="t_ov")
            final_ov = ov_card if after_ov is None else after_ov
            self.assertIn("總計 NT$29,736", final_ov)
            self.assertIn("NT$22,572", final_ov)
            self.assertIn("NT$7,164", final_ov)

            # Hard cap on web_search per turn prevents 108-search spirals; resets across turns & ignores empty turn_id
            for i in range(plugin.MAX_SEARCHES_PER_TURN):
                self.assertIsNone(plugin.pre_tool_call("web_search", {"query": f"q{i}"}, session_id="s_cap", turn_id="t_cap"))
            blocked = plugin.pre_tool_call("web_search", {"query": "too_many"}, session_id="s_cap", turn_id="t_cap")
            self.assertIsInstance(blocked, dict)
            self.assertEqual(blocked.get("action"), "block")
            # Next turn resets counter
            self.assertIsNone(plugin.pre_tool_call("web_search", {"query": "fresh"}, session_id="s_cap", turn_id="t_cap_2"))
            # Empty turn_id does not accumulate across turns
            for i in range(plugin.MAX_SEARCHES_PER_TURN + 2):
                self.assertIsNone(plugin.pre_tool_call("web_search", {"query": f"u{i}"}, session_id="s_cap", turn_id=""))
        finally:
            if old is None:
                os.environ.pop("HERMES_HOME", None)
            else:
                os.environ["HERMES_HOME"] = old

    def test_local_filters_by_place_name_across_areas(self):
        d = Path(scratch.new_dir("travel-local-name"))
        shared = d / "shared" / "travel-workflow"
        shared.mkdir(parents=True)
        (shared / "preferences.json").write_text(
            json.dumps({"origin": "新北市新莊區", "public_transit": False, "traveler_count": 2}, ensure_ascii=False),
            encoding="utf-8",
        )
        html = d / "wellspring.html"
        html.write_text(
            "<html><head><title>晶泉丰旅</title></head><body>"
            "<p>國人限定｜週一至週四入住贈送沐蘭面膜乙盒(市值$980元)</p>"
            "<p>每房贈禮盒(價值 $998)</p>"
            "<p>泉茗客房 NT$8,550（含價值$998禮盒）</p><p>電話：02-7735-5000</p></body></html>",
            encoding="utf-8",
        )
        import datetime as dt
        today_iso = dt.date.today().isoformat()
        places = [
            {
                "name": "北投晶泉丰旅", "area": "北投", "kind": "住宿",
                "official": "https://beitou.wellspringbysilks.com/",
                "price_page": "https://member.silkshotelgroup.com/SPBT/Package/Search",
                "phone": "02-7735-5000", "prices": ["泉音客房｜NT$13,500"], "free": False,
                "checked_at": today_iso, "added_at": today_iso, "status": "ok",
            },
            {
                "name": "礁溪晶泉丰旅", "area": "礁溪", "kind": "溫泉",
                "official": "https://jiaoxi.wellspringbysilks.com/tw/index",
                "price_page": "https://member.silkshotelgroup.com/SPYJ/Package/Search",
                "phone": "02-7735-5000", "prices": ["泉茗客房｜NT$8,550"], "free": False,
                "checked_at": today_iso, "added_at": today_iso, "status": "ok",
            },
            {
                "name": "其他溫泉旅館", "area": "烏來", "kind": "溫泉",
                "official": "https://other.example/", "price_page": "https://other.example/p",
                "phone": "02-2661-0000", "prices": ["雙人湯屋｜NT$1,200"], "free": False,
                "checked_at": today_iso, "added_at": today_iso, "status": "ok",
            },
        ]
        places_path = shared / "places.json"
        places_path.write_text(json.dumps({"places": places}, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(
            [
                sys.executable, str(REPO / "scripts/travel.py"), "local",
                "--name", "晶泉丰旅", "--date", "2026-12-05", "--nights", "1",
                "--hermes-root", str(d), "--places", str(places_path), "--html-file", str(html),
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("北投晶泉丰旅", proc.stdout)
        self.assertIn("礁溪晶泉丰旅", proc.stdout)
        self.assertIn("NT$8,550", proc.stdout)
        self.assertNotIn("NT$980", proc.stdout)
        self.assertNotIn("NT$998", proc.stdout)
        self.assertNotIn("其他溫泉旅館", proc.stdout)
        self.assertIn("晶泉丰旅", proc.stdout.splitlines()[1])

        miss = subprocess.run(
            [
                sys.executable, str(REPO / "scripts/travel.py"), "local",
                "--name", "不存在飯店", "--date", "2026-12-05",
                "--hermes-root", str(d), "--places", str(places_path), "--html-file", str(html),
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(miss.returncode, 1)
        self.assertIn("名稱=不存在飯店", miss.stderr)

    def test_overseas_japan_multi_city_compare_picks_cheapest_and_formats_diffs(self):
        travel = load_travel()
        self.assertEqual(travel.resolve_overseas_cities("日本"), ["福岡", "大阪", "沖繩", "東京"])
        self.assertEqual(travel.resolve_overseas_cities("福岡,大阪、沖繩/福岡"), ["福岡", "大阪", "沖繩"])

        d = Path(scratch.new_dir("overseas-jp-compare"))
        shared = d / "shared" / "travel-workflow"
        shared.mkdir(parents=True)
        (shared / "preferences.json").write_text(json.dumps({"traveler_count": 2}, ensure_ascii=False), encoding="utf-8")

        f_fuk = d / "fuk.txt"
        f_osa = d / "osa.txt"
        f_oka = d / "oka.txt"
        f_tyo = d / "tyo.txt"
        # 福岡: NT$35,468 (from SAMPLE_FULL_SERVICE, first confirmed double room)
        f_fuk.write_text(SAMPLE_FULL_SERVICE, encoding="utf-8")
        # 大阪: NT$27,298 (from SAMPLE_LCC_SEPARATE)
        f_osa.write_text(SAMPLE_LCC_SEPARATE, encoding="utf-8")
        # 沖繩: cheapest at NT$23,298
        f_oka.write_text(
            SAMPLE_LCC_SEPARATE.replace("大阪", "沖繩").replace("NT$9,007", "NT$7,007").replace("NT$27,298", "NT$23,298"),
            encoding="utf-8",
        )
        # 東京: rate limited / unconfirmed
        f_tyo.write_text("Google 暫時限流，這次沒讀到航班。", encoding="utf-8")

        proc = subprocess.run(
            [
                sys.executable, str(TRAVEL), "overseas", "日本", "2027-01-18", "2027-01-22",
                "--guests", "2", "--hermes-root", str(d),
                "--raw-output", f"{f_fuk},{f_osa},{f_oka},{f_tyo}",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("01/18–01/22 沖繩 5天4夜（2人）", out)
        self.assertIn("總計 NT$23,298", out)
        self.assertIn("📊 比價：沖繩 NT$23,298（最便宜）｜大阪 貴 NT$4,000｜福岡 貴 NT$12,170｜東京 未確認", out)

        jproc = subprocess.run(
            [
                sys.executable, str(TRAVEL), "overseas", "日本", "2027-01-18", "2027-01-22",
                "--guests", "2", "--hermes-root", str(d), "--json",
                "--raw-output", f"{f_fuk},{f_osa},{f_oka},{f_tyo}",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(jproc.returncode, 0, jproc.stderr)
        data = json.loads(jproc.stdout)
        self.assertEqual(data["phone_check"]["problems"], [])
        self.assertEqual(
            data["comparison"],
            [
                {"city": "沖繩", "total": 23298},
                {"city": "大阪", "total": 27298},
                {"city": "福岡", "total": 35468},
                {"city": "東京", "total": None},
            ],
        )

        # When all cities are rate-limited / unconfirmed, compare line explicitly states all cities are unconfirmed
        all_unconf = subprocess.run(
            [
                sys.executable, str(TRAVEL), "overseas", "日本", "2027-01-18", "2027-01-22",
                "--guests", "2", "--hermes-root", str(d),
                "--raw-output", f"{f_tyo},{f_tyo},{f_tyo},{f_tyo}",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(all_unconf.returncode, 0, all_unconf.stderr)
        self.assertIn("📊 比價：福岡、大阪、沖繩、東京 皆未確認", all_unconf.stdout)

    def test_overseas_japan_sql_rankings_from_trip_bot_db(self):
        import sqlite3
        import datetime as dt
        travel = load_travel()
        d = Path(scratch.new_dir("trip-bot-sql"))
        db_path = d / "trip-bot.db"
        con = sqlite3.connect(str(db_path))
        con.executescript("""
            CREATE TABLE watches (id TEXT PRIMARY KEY, regionLabel TEXT, tripLength TEXT, active INTEGER);
            CREATE TABLE observations (id INTEGER PRIMARY KEY, watchId TEXT, city TEXT, outboundDate TEXT, returnDate TEXT, stops INTEGER, price REAL, scannedAt TEXT);
        """)
        now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        old_iso = "2020-01-01T00:00:00Z"
        con.executemany("INSERT INTO watches VALUES (?, ?, ?, ?)", [
            ("w_wknd", "日本", "weekend", 1),
            ("w_week", "日本", "week", 1),
            ("w_kr", "韓國", "weekend", 1),
        ])
        con.executemany("INSERT INTO observations (watchId, city, outboundDate, returnDate, stops, price, scannedAt) VALUES (?, ?, ?, ?, ?, ?, ?)", [
            ("w_wknd", "Okinawa", "2027-01-18", "2027-01-22", 0, 5115, now_iso),
            ("w_wknd", "Fukuoka", "2027-01-18", "2027-01-22", 0, 7063, now_iso),
            ("w_wknd", "Osaka", "2027-01-18", "2027-01-22", 0, 7924, now_iso),
            ("w_wknd", "Tokyo", "2027-01-18", "2027-01-22", 0, 9010, now_iso),
            ("w_wknd", "Sapporo", "2027-01-18", "2027-01-22", 1, 3000, now_iso),   # stops=1 ignored
            ("w_wknd", "Nagoya", "2027-01-18", "2027-01-22", 0, 2000, old_iso),    # stale ignored
            ("w_kr", "Seoul", "2027-01-18", "2027-01-22", 0, 4000, now_iso),       # non-Japan ignored
        ])
        con.commit()
        con.close()

        total, ranked = travel.query_japan_sql_rankings(db_path, nights=4, outbound="2027-01-18")
        self.assertEqual(total, 4)
        self.assertEqual(
            ranked,
            [("Okinawa", "沖繩", 5115), ("Fukuoka", "福岡", 7063), ("Osaka", "大阪", 7924), ("Tokyo", "東京", 9010)],
        )
        line = travel.format_sql_japan_line(total, ranked)
        self.assertEqual(line, "📊 已掃 4 城近期機票參考（每人）\n• 沖繩 NT$5,115｜福岡 貴 NT$1,948｜大阪 貴 NT$2,809")

        # Integration test of cmd_overseas SQL-first flow: #1 Okinawa unconfirmed -> falls back to #2 Fukuoka
        from unittest import mock
        import io
        import contextlib
        shared = d / "shared" / "travel-workflow"
        shared.mkdir(parents=True)
        (shared / "preferences.json").write_text(json.dumps({"traveler_count": 2}, ensure_ascii=False), encoding="utf-8")

        def fake_fetch(_prefix, _cwd, city_en, _ob, _ret, _guests, _timeout=180):
            if city_en == "Okinawa":
                return 0, "這次沒讀到航班。"
            return 0, SAMPLE_FULL_SERVICE

        buf = io.StringIO()
        with mock.patch.object(travel, "resolve_scanner_cmd", return_value=(["node", "cli.js"], d)), \
             mock.patch.object(travel, "check_calendar_conflict", return_value=None), \
             mock.patch.object(travel, "_fetch_one_overseas_city", side_effect=fake_fetch), \
             contextlib.redirect_stdout(buf):
            rc = travel.main(["overseas", "日本", "2027-01-18", "2027-01-22", "--guests", "2", "--hermes-root", str(d), "--trip-db", str(db_path), "--json"])
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue())
        self.assertEqual(res["comparison"]["source"], "trip_bot_sql")
        self.assertEqual(res["comparison"]["live_checked"], [
            {"city": "沖繩", "live_total": None},
            {"city": "福岡", "live_total": 35468},
        ])
        self.assertIn("已掃 4 城近期機票參考", res["message"])
        self.assertEqual(res["phone_check"]["problems"], [])

        # Rate-limit fast stop: do not hammer cities #2/#3 when #1 hits Google rate-limit
        rate_calls = []

        def fake_rate_limited(_prefix, _cwd, city_en, _ob, _ret, _guests, _timeout=180):
            rate_calls.append(city_en)
            return 0, "Google 暫時限流，這次沒讀到航班。"

        buf2 = io.StringIO()
        with mock.patch.object(travel, "resolve_scanner_cmd", return_value=(["node", "cli.js"], d)), \
             mock.patch.object(travel, "check_calendar_conflict", return_value=None), \
             mock.patch.object(travel, "_fetch_one_overseas_city", side_effect=fake_rate_limited), \
             contextlib.redirect_stdout(buf2):
            rc2 = travel.main(["overseas", "日本", "2027-01-18", "2027-01-22", "--guests", "2", "--hermes-root", str(d), "--trip-db", str(db_path), "--json"])
        self.assertEqual(rc2, 0)
        self.assertEqual(rate_calls, ["Okinawa"])
        res2 = json.loads(buf2.getvalue())
        self.assertIn("Google 暫時限流", res2["message"])
        self.assertIn("已掃 4 城近期機票參考", res2["message"])

    def test_local_budget_auto_falls_back_to_daytrip_when_no_overnight_fits(self):
        import datetime as dt
        travel = load_travel()
        d = Path(scratch.new_dir("travel-budget-daytrip"))
        shared = d / "shared" / "travel-workflow"
        shared.mkdir(parents=True)
        (shared / "preferences.json").write_text(
            json.dumps({"traveler_count": 2, "origin": "新北市新莊區", "public_transit": False}, ensure_ascii=False),
            encoding="utf-8",
        )
        today = dt.date.today().isoformat()
        places_list = [
            {"name": "貴貴溫泉飯店", "area": "北投", "kind": "住宿", "official": "https://exp.example/rooms",
             "price_page": "https://exp.example/rooms", "phone": "02-2891-0001", "prices": ["雙人房 假日 NT$6,000"],
             "free": False, "checked_at": today, "added_at": today, "status": "ok"},
            {"name": "平價步道A", "area": "瑞芳", "kind": "自然步道、看風景", "official": "https://a.example/trail",
             "price_page": "https://a.example/trail", "phone": "", "prices": [],
             "free": "unlisted", "checked_at": today, "added_at": today, "status": "ok"},
            {"name": "平價漁港B", "area": "八里", "kind": "海邊", "official": "https://b.example/port",
             "price_page": "https://b.example/port", "phone": "", "prices": [],
             "free": "unlisted", "checked_at": today, "added_at": today, "status": "ok"},
            {"name": "平價老街C", "area": "三峽", "kind": "老街、小吃、夜市", "official": "https://c.example/street",
             "price_page": "https://c.example/street", "phone": "", "prices": [],
             "free": "unlisted", "checked_at": today, "added_at": today, "status": "ok"},
        ]
        places_db = shared / "places.db"
        places_mod = travel.load_module("places", "places.py")
        places_mod.write_places(places_db, places_list)
        evidence = travel.load_module("page_evidence", "page_evidence.py")
        evidence.save_snapshot(d, "https://exp.example/rooms", "雙人房 假日 NT$6,000\n電話：02-2891-0001")
        for u, title in (("https://a.example/trail", "平價步道A 開放時間"),
                         ("https://b.example/port", "平價漁港B 交通資訊"),
                         ("https://c.example/street", "平價老街C 商圈介紹")):
            evidence.save_snapshot(d, u, title)

        def fake_read_all(urls, _args):
            out = []
            for u in urls:
                if "exp.example" in u:
                    out.append((u, ("貴貴溫泉飯店", ["雙人房 假日 NT$6,000"], ["02-2891-0001"]), None))
                else:
                    out.append((u, ("景點介紹", [], []), None))
            return out

        from unittest import mock
        import io, contextlib
        prices_mod = travel.load_module("page_prices", "page-prices.py")
        next_sat = travel.next_saturday()
        buf = io.StringIO()
        with mock.patch.object(prices_mod, "read_all", side_effect=fake_read_all), \
             mock.patch.object(travel, "fetch_live_taiwan_hotels", return_value={"status": "no_hotels", "hotels": []}), \
             mock.patch.object(travel, "check_calendar_conflict", return_value=None), \
             contextlib.redirect_stdout(buf):
            rc = travel.main([
                "local", "--date", next_sat, "--nights", "1", "--guests", "2", "--budget", "1000",
                "--hermes-root", str(d), "--places", str(places_db), "--preferences", str(shared / "preferences.json"),
                "--history", str(shared / "recommended.json"),
            ])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("預算內無過夜改一日遊", out)
        self.assertIn("平價步道A", out)
        self.assertIn("平價漁港B", out)
        self.assertIn("平價老街C", out)

        # Network errors on all overnight pages + unavailable live hotels must NOT falsely trigger day-trip fallback
        buf_err = io.StringIO()
        with mock.patch.object(prices_mod, "read_all", side_effect=lambda urls, _a: [(u, None, "timeout") for u in urls]), \
             mock.patch.object(travel, "fetch_live_taiwan_hotels", return_value={"status": "error", "hotels": []}), \
             mock.patch.object(travel, "check_calendar_conflict", return_value=None), \
             contextlib.redirect_stderr(buf_err):
            rc_err = travel.main([
                "local", "--date", next_sat, "--nights", "1", "--guests", "2", "--budget", "1000",
                "--hermes-root", str(d), "--places", str(places_db), "--preferences", str(shared / "preferences.json"),
                "--history", str(shared / "recommended.json"),
            ])
        self.assertEqual(rc_err, 1)

        # Price-aware sorting puts an affordable cached inn ahead of expensive hotels
        many = [
            {"name": f"豪華飯店{i}", "area": "北投", "kind": "住宿", "official": f"https://lux{i}.example/rooms",
             "price_page": f"https://lux{i}.example/rooms", "phone": "", "prices": ["雙人房 假日 NT$15,000"],
             "free": False, "checked_at": today, "added_at": today, "status": "ok"}
            for i in range(12)
        ] + [
            {"name": "平價小宿", "area": "礁溪", "kind": "住宿", "official": "https://cheap.example/rooms",
             "price_page": "https://cheap.example/rooms", "phone": "", "prices": ["雙人房 假日 NT$2,200"],
             "free": False, "checked_at": today, "added_at": today, "status": "ok"}
        ]
        selected = travel._select_local_candidates(
            places_mod, many, [],
            prefs={"origin": "新北市新莊區"}, effective_kind="住宿", area=None, name_filter=None,
            nights=1, guests=2, is_weekend=True, trip_date=dt.date.fromisoformat(next_sat),
            cheaper_than=6000, budget=None, limit=9,
        )
        self.assertEqual(selected[0]["name"], "平價小宿")

    def test_local_overnight_supplements_with_live_google_hotels_and_filters_budget(self):
        import datetime as dt
        import io
        import contextlib
        from unittest import mock

        travel = load_travel()
        d = Path(scratch.new_dir("travel-live-tw-hotels"))
        shared = d / "shared" / "travel-workflow"
        shared.mkdir(parents=True)
        (shared / "preferences.json").write_text(
            json.dumps({
                "traveler_count": 2,
                "origin": "新北市新莊區",
                "public_transit": False,
                "hot_spring_stay": {"disqualified": ["黑名單溫泉（評價差）"]},
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        today = dt.date.today().isoformat()
        next_sat = travel.next_saturday()
        next_sun = (dt.date.fromisoformat(next_sat) + dt.timedelta(days=1)).isoformat()

        # Static places.db only has 1 affordable inn (小森林民宿 NT$2,100)
        places_db = shared / "places.db"
        places_mod = travel.load_module("places", "places.py")
        places_mod.write_places(places_db, [
            {"name": "小森林民宿", "area": "礁溪", "kind": "住宿", "official": "https://forest.example/rooms",
             "price_page": "https://forest.example/rooms", "phone": "03-988-0001", "prices": ["雙人房 假日 NT$2,100"],
             "free": False, "checked_at": today, "added_at": today, "status": "ok"},
        ])
        evidence = travel.load_module("page_evidence", "page_evidence.py")
        evidence.save_snapshot(d, "https://forest.example/rooms", "雙人房 假日 NT$2,100\n電話：03-988-0001")

        # Simulated `deals hotels 礁溪` output: 1 disqualified, 1 duplicate, 2 valid affordable, 1 over budget
        raw_hotels = d / "raw_jiaoxi_hotels.txt"
        raw_hotels.write_text(
            "🏨 *礁溪 住宿*\n12/12(六)–12/13(日)・1 晚\n\n"
            "1. [黑名單溫泉](https://www.google.com/travel/search?q=bad)\n"
            "⭐4.0・雙人房・📍礁溪\n"
            "每晚含稅 NT$1,800\n"
            "在 [Booking](https://www.booking.com/hotel/tw/bad-spring.zh-tw.html) 訂\n"
            "1晚 NT$1,800\n"
            "每人 NT$900\n\n"
            "2. [小森林民宿](https://www.google.com/travel/search?q=dup)\n"
            "⭐4.4・雙人房・📍礁溪\n"
            "每晚含稅 NT$2,200\n"
            "在 [Booking](https://www.booking.com/hotel/tw/forest.zh-tw.html) 訂\n"
            "1晚 NT$2,200\n\n"
            "3. [礁溪平價湯旅](https://www.google.com/travel/search?q=cheap1)\n"
            "⭐4.3・雙人房・📍礁溪\n"
            "每晚含稅 NT$2,650\n"
            "在 [Booking](https://www.booking.com/hotel/tw/jiaoxi-cheap1.zh-tw.html?gclid=dropme) 訂\n"
            "1晚 NT$2,650\n"
            "每人 NT$1,325\n\n"
            "4. [宜蘭青旅雙人館](https://www.google.com/travel/search?q=cheap2)\n"
            "⭐4.5・標準雙人房・📍礁溪\n"
            "每晚含稅 NT$3,100\n"
            "在 [Agoda](https://www.agoda.com/yilan-inn/hotel/yilan-tw.html) 訂\n"
            "1晚 NT$3,100\n\n"
            "5. [礁溪超貴渡假村](https://www.google.com/travel/search?q=exp)\n"
            "⭐4.8・豪華雙人房・📍礁溪\n"
            "每晚含稅 NT$7,500\n"
            "在 [Booking](https://www.booking.com/hotel/tw/expensive.zh-tw.html) 訂\n"
            "1晚 NT$7,500\n",
            encoding="utf-8",
        )

        # Verify parse_deals_hotels parses Taiwan hotels cleanly (no wrong-country rejection)
        parsed = travel.parse_deals_hotels(raw_hotels.read_text(encoding="utf-8"), "礁溪", next_sat, next_sun, 2)
        self.assertEqual(parsed["status"], "ok")
        self.assertEqual(len(parsed["hotels"]), 5)

        prices_mod = travel.load_module("page_prices", "page-prices.py")
        buf = io.StringIO()
        with mock.patch.object(prices_mod, "read_all", return_value=[
            ("https://forest.example/rooms", ("小森林民宿", ["雙人房 假日 NT$2,100"], ["03-988-0001"]), None),
        ]), mock.patch.object(travel, "check_calendar_conflict", return_value=None), contextlib.redirect_stdout(buf):
            rc = travel.main([
                "local", "--area", "礁溪", "--date", next_sat, "--nights", "1", "--guests", "2",
                "--budget", "3500", "--hermes-root", str(d), "--places", str(places_db),
                "--preferences", str(shared / "preferences.json"), "--history", str(shared / "recommended.json"),
                "--raw-hotels-output", str(raw_hotels),
            ])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        # Merged 3 packages sorted cheapest-first: 小森林民宿 (2100), 礁溪平價湯旅 (2650), 宜蘭青旅雙人館 (3100)
        self.assertIn("3 個方案，點連結就能訂", out)
        self.assertIn("① 小森林民宿", out)
        self.assertIn("03-988-0001", out)  # static place's phone stays visible in merged output
        self.assertIn("② 礁溪平價湯旅｜雙人房", out)
        self.assertIn("③ 宜蘭青旅雙人館｜標準雙人房", out)
        self.assertIn("總計 NT$2,650（預算剩 NT$850）", out)
        self.assertIn("[Booking](https://www.booking.com/hotel/tw/jiaoxi-cheap1.zh-tw.html)", out)
        self.assertNotIn("gclid=dropme", out)
        self.assertNotIn("黑名單溫泉", out)
        self.assertNotIn("礁溪超貴渡假村", out)
        # Must pass phone-check.py with 0 problems
        phone_check = travel.load_module("phone_check", "phone-check.py")
        self.assertEqual(phone_check.check(out)["problems"], [])

        # _taiwan_live_areas maps known sub-areas and never passes unknown areas raw to the scanner
        self.assertEqual(travel._taiwan_live_areas("瑞芳", None, {}, 1), ["九份"])
        self.assertEqual(travel._taiwan_live_areas("新莊", None, {}, 1), ["新北"])
        self.assertEqual(travel._taiwan_live_areas("未知小村", None, {}, 1), [])

        # Live hotels + calendar conflict: only the final sent packages are remembered in history
        cal_hist = shared / "recommended_cal.json"
        buf_cal = io.StringIO()
        with mock.patch.object(prices_mod, "read_all", return_value=[
            ("https://forest.example/rooms", ("小森林民宿", ["雙人房 假日 NT$2,100"], ["03-988-0001"]), None),
        ]), mock.patch.object(travel, "check_calendar_conflict", return_value="12/12 家庭聚餐"), contextlib.redirect_stdout(buf_cal):
            rc_cal = travel.main([
                "local", "--area", "礁溪", "--date", next_sat, "--nights", "1", "--guests", "2",
                "--budget", "3500", "--hermes-root", str(d), "--places", str(places_db),
                "--preferences", str(shared / "preferences.json"), "--history", str(cal_hist),
                "--raw-hotels-output", str(raw_hotels),
            ])
        self.assertEqual(rc_cal, 0)
        cal_out = buf_cal.getvalue()
        self.assertIn("⚠️ 行事曆：", cal_out)
        self.assertEqual(phone_check.check(cal_out)["problems"], [])
        saved_hist = json.loads(cal_hist.read_text(encoding="utf-8"))
        # History count matches actually sent packages (2 if trimmed for phone lines, else 3)
        sent_marks = sum(1 for m in ("① ", "② ", "③ ") if m in cal_out)
        self.assertEqual(len(saved_hist), sent_marks)

        # Even when places.db has 0 candidates for an area (e.g. 台中), live Google Hotels still delivers 3 options
        empty_db = shared / "empty_places.db"
        places_mod.write_places(empty_db, [])
        buf_tc = io.StringIO()
        with mock.patch.object(travel, "check_calendar_conflict", return_value=None), contextlib.redirect_stdout(buf_tc):
            rc_tc = travel.main([
                "local", "--area", "台中", "--date", next_sat, "--nights", "1", "--guests", "2",
                "--budget", "3500", "--hermes-root", str(d), "--places", str(empty_db),
                "--preferences", str(shared / "preferences.json"), "--history", str(shared / "recommended2.json"),
                "--raw-hotels-output", str(raw_hotels),
            ])
        self.assertEqual(rc_tc, 0)
        self.assertIn("3 個方案，點連結就能訂", buf_tc.getvalue())
        self.assertEqual(phone_check.check(buf_tc.getvalue())["problems"], [])


if __name__ == "__main__":
    unittest.main()
