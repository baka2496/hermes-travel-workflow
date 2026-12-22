/** One hotel card from a Google Hotels search list. Prices are Google's nightly rate. */
export interface HotelListQuote {
  name: string;
  nightly: number;
  rating: number | null;
  badge: string | null; // Google's own label, e.g. "GREAT DEAL"
  stars: number | null; // Google's hotel class ("a 3-star hotel"); null for guesthouses, hostels and rentals
  /** Google's comparison with this hotel's own usual price, e.g. 22 for "22% less than usual". */
  belowUsualPct?: number | null;
  /**
   * A shared large bath (大浴場, separated by sex, used by choice) besides the rooms' own
   * bathrooms. Google files its photos under "Bathroom", which read as a shared bathroom.
   */
  publicBath?: boolean;
  /** Its "View prices" link from the list, which opens its prices panel for the stay directly. */
  link?: string;
}

/**
 * Google rates a hotel's current price against its own usual price only in
 * the list's link labels: "Prices starting from NT$2,796, <name> DEAL 22% less
 * than usual". Returns hotel name → percent below usual.
 */
export interface SiteRating { site: string; score: number; reviews: number }

/**
 * Ratings other travel sites give a hotel, as its Reviews tab lists them
 * ("Tripadvisor\n4.5/5 · 11 reviews"). Used when Google hides its own score;
 * the site with the most reviews wins.
 */
export function bestSiteRating(reviewsText: string): SiteRating | null {
  const lines = reviewsText.split('\n').map(line => line.trim()).filter(Boolean);
  let best: SiteRating | null = null;
  for (let index = 1; index < lines.length; index++) {
    const match = /^([1-5](?:\.\d)?)\/5\s*·\s*([\d,]+) reviews?$/i.exec(lines[index]!);
    if (!match) continue;
    const rating = { site: lines[index - 1]!, score: Number(match[1]), reviews: Number(match[2]!.replace(/,/g, '')) };
    if (!best || rating.reviews > best.reviews) best = rating;
  }
  return best;
}

// Labels separate words with no-break and narrow spaces; card names use plain ones.
const normalizeLabel = (label: string) => label.replace(/\s+/g, ' ').trim();

/** Guest ratings from link labels ("4.3 out of 5 stars from 350 reviews, <name>"), for layouts that do not print them. */
export function parseLabelRatings(labels: readonly string[]): Map<string, number> {
  const found = new Map<string, number>();
  for (const label of labels) {
    const match = /^([1-5](?:\.\d)?) out of 5 stars from [\d.,]+K? reviews, (.+)$/i.exec(normalizeLabel(label));
    if (match) found.set(match[2]!.trim(), Number(match[1]));
  }
  return found;
}

export function parseBelowUsual(labels: readonly string[]): Map<string, number> {
  const found = new Map<string, number>();
  for (const label of labels) {
    const match = /^Prices starting from \S+, (.+?) (?:GREAT DEAL|GREAT PRICE|DEAL) (\d{1,2})% less than usual$/i.exec(normalizeLabel(label));
    if (match) found.set(match[1]!.trim(), Number(match[2]));
  }
  return found;
}

export interface HotelSummary {
  checkIn: string;
  checkOut: string;
  nights: number;
  hotels: number;
  cheapest: HotelListQuote;
  /** Cheapest among hotels rated at least GOOD_RATING, when one is listed. */
  cheapestGood: HotelListQuote | null;
  deals: number; // cards Google marks as a deal
}

const PRICE = /^(?:NT\$|[A-Z]{1,3}\$|[A-Z]{3}\s?|[$¥€£])\s?(\d{1,3}(?:,\d{3})+|\d+)$/;
const BADGE = /^(?:GREAT DEAL|GREAT PRICE|DEAL|\d{1,2}% less than usual)$/i;
const RATING = /^[1-5]\.\d$/;
const STARS = /\b([1-5])-star hotel\b/;
const PUBLIC_BATH = /\b(public bath|hot spring|onsen|outdoor bath)\b|大浴場|公共澡堂|溫泉/i;
export const GOOD_RATING = 3.5;
export const MIN_STARS = 2;
// Shared-room stays: these names sell beds, not rooms.
const SHARED_ROOM = /hostel|capsule|dorm|guest ?house|backpacker|bunk|ゲストハウス|カプセル|ドミトリー|ホステル|相部屋|青年旅/i;

/**
 * A stay the traveller gets to themselves: Google lists it with a hotel class
 * of at least two stars and its name does not advertise beds. Hostels, capsule
 * hotels and guesthouses usually carry no class and are cheapest, so without
 * this check they would top every list.
 */
export function isPrivateHotel(hotel: Pick<HotelListQuote, 'name' | 'stars'>): boolean {
  return hotel.stars !== null && hotel.stars >= MIN_STARS && !SHARED_ROOM.test(hotel.name);
}

/**
 * Parse Google Hotels list text. A card is: name, optional badge, price, then
 * either a rating or "View prices". Requiring that trailing line keeps filter
 * chips such as "Under $1,500" from being read as hotels.
 */
// "for a 3-star hotel", "with excellent reviews", "62% less than usual" (2026-11-21).
const PRICE_NOTE = /^for an? [1-5]-star hotel$|^with [a-z ]*reviews$|^\d+% less than usual$/i;

export function parseHotelList(text: string): HotelListQuote[] {
  const lines = text.split('\n').map(line => line.trim()).filter(Boolean);
  const hotels: HotelListQuote[] = [];
  const seen = new Set<string>();
  for (let index = 1; index < lines.length; index++) {
    const price = PRICE.exec(lines[index]!);
    if (!price) continue;
    // A badged card has a note under its price ("for a 3-star hotel", "62% less than usual"); the
    // rating follows the note. These cards were dropped, the cheapest of a list among them (2026-11-21).
    const noted = PRICE_NOTE.test(lines[index + 1] ?? '');
    const after = lines[index + (noted ? 2 : 1)] ?? '';
    // Two list layouts: price then rating, or price then the amenities/class lines.
    if (!RATING.test(after) && after !== 'View prices' && !/^Amenities for |^[1-5]-star hotel/.test(after)) continue;
    let nameIndex = index - 1;
    let badge: string | null = null;
    if (BADGE.test(lines[nameIndex]!)) { badge = lines[nameIndex]!.toUpperCase(); nameIndex -= 1; }
    const name = lines[nameIndex] && normalizeLabel(lines[nameIndex]!);
    if (!name || name.length > 120 || PRICE.test(name) || BADGE.test(name) || seen.has(name)) continue;
    const nightly = Number(price[1]!.replace(/,/g, ''));
    if (!Number.isFinite(nightly) || nightly <= 0) continue;
    seen.add(name);
    // The class sits a few lines below the price ("Amenities for X, a 3-star hotel." or "3-star hotel").
    // The amenities line also says whether there is a large public bath ("Public bath", "Hot spring").
    let stars: number | null = null;
    let publicBath = false;
    for (let next = index + 1; next < Math.min(lines.length, index + 15) && lines[next] !== 'View prices'; next++) {
      if (PUBLIC_BATH.test(lines[next]!)) publicBath = true;
      const match = STARS.exec(lines[next]!);
      if (match && stars === null) stars = Number(match[1]);
    }
    hotels.push({ name, nightly, rating: RATING.test(after) ? Number(after) : null, badge, stars, ...(publicBath ? { publicBath } : {}) });
  }
  return hotels;
}

const DAY_MS = 86_400_000;

/** beds: what the panel says under the room ("1 single bed"), when it says it. */
export interface RoomOffer { name: string; nightly: number; beds?: string[] }
export type RoomCheck =
  | { status: 'private'; room: RoomOffer; options: RoomOffer[]; alsoShared: boolean } // room: cheapest one you do not share; options: every private room listed, cheapest first; alsoShared: dorm beds listed too
  | { status: 'shared' } // every listed room is a bed in a shared room
  | { status: 'unknown' }; // the prices panel named no rooms

const ROOM_NAME = /room|bed|dorm|suite|twin|double|single|studio|apartment|capsule|cabin|bunk|ルーム|和室|洋室|ツイン|ダブル|シングル|部屋/i;
const SHARED_ROOM_TYPE = /dorm|bunk|capsule|cabin|bed in|shared room|mixed|ドミトリー|カプセル|相部屋|床位/i;

/**
 * A bed sold in a room shared with strangers ("Bunk Bed in Mixed Dormitory Room"). Narrower than
 * SHARED_ROOM_TYPE: a private room may have a bunk bed ("Superior Twin Room, 1 bunk bed").
 */
export function isDormBed(roomName: string): boolean {
  return /dorm|capsule|bed in|shared room|mixed|ドミトリー|カプセル|相部屋|床位/i.test(roomName);
}

const BED_COUNT = /(\d+ [a-z-]+(?: [a-z-]+)? (?:bed|futon)s?)/gi;
const BED_LINE = /^\d+ [a-z- ]*(?:bed|futon)s?\b/i;

/**
 * Room offers named in a Google Hotels prices panel ("Featured options").
 * A room is a room-like line followed, past at most two condition lines, by
 * its nightly price; provider rows ("Booking.com", "NT$…") are not room-like.
 */
export function parseRoomOffers(panelText: string): RoomOffer[] {
  const lines = panelText.split('\n').map(line => line.trim()).filter(Boolean);
  const start = lines.findIndex(line => /Featured options/i.test(line));
  const end = lines.findIndex((line, index) => index > start && /^All options$/i.test(line));
  if (start < 0) return [];
  const section = lines.slice(start + 1, end > start ? end : undefined);
  const rooms: RoomOffer[] = [];
  for (let index = 0; index < section.length; index++) {
    const name = section[index]!;
    // A bed line ("1 single bed · Free cancellation…") describes the room above it; it is no room itself.
    if (!ROOM_NAME.test(name) || PRICE.test(name) || name.length > 140 || BED_LINE.test(name)) continue;
    for (let next = index + 1; next <= index + 3 && next < section.length; next++) {
      const price = PRICE.exec(section[next]!);
      if (price) {
        // The bed line between name and price ("1 single bed · Free cancellation until Jan 16").
        const beds = section.slice(index + 1, next).flatMap(line => [...line.matchAll(BED_COUNT)].map(match => match[1]!));
        rooms.push({ name, nightly: Number(price[1]!.replace(/,/g, '')), ...(beds.length ? { beds } : {}) });
        break;
      }
      if (ROOM_NAME.test(section[next]!) && !/cancellation|guests?|breakfast|balcony/i.test(section[next]!) && !BED_LINE.test(section[next]!)) break;
    }
  }
  return rooms;
}

/**
 * A hotel's photos: rooms are per room type, from the prices panel's room rows (each sold room
 * shows its own photo); bedroom and bathroom come from the Photos tab's groups.
 */
export interface HotelPhotos { rooms: { name: string; url: string }[]; bedroom: string[]; bathroom: string[] }

/**
 * A room row of Google's price panel, as kept with its photo: "Semi Double Room - Non-Smoking1 double
 * bedNT$3,205NT$3,205NT$19,233Visit site" → name, beds, nightly and stay total. For a hotel neither
 * Booking nor Trip.com sells, these rows are the room types the user can look at (2026-10-19).
 */
export function parseGoogleRoomRow(text: string): { name: string; beds: string[]; nightly: number | null; stayTotal: number | null; guests: number | null } {
  const cleaned = text.replace(/^Cheapest combo rooms?/i, '').replace(/Visit site.*$/i, '');
  const name = cleaned.split(/\d+ [a-z-]*\s?(?:bed|futon)s?|NT\$|·/i)[0]!.trim();
  const beds = [...cleaned.matchAll(/(\d+ [a-z-]+(?: [a-z-]+)? (?:bed|futon)s?)/gi)].map(match => match[1]!);
  const amounts = [...cleaned.matchAll(/NT\$([\d,]+)/g)].map(match => Number(match[1]!.replace(/,/g, '')));
  const guests = /for (\d) adults?|\((\d) ?persons?\)/i.exec(name);
  return { name, beds, nightly: amounts[0] ?? null, stayTotal: amounts.length >= 3 ? amounts.at(-1)! : null,
    guests: guests ? Number(guests[1] ?? guests[2]) : null };
}

/** One room type however each site words it: "Cozy Room for 2 Adults - Non-Smoking" = "Cozy Room (for 2 Adults), Non Smoking". */
export const roomKey = (name: string) => name.toLowerCase().replace(/non[- ]?smoking/g, '').replace(/[^a-z0-9]/g, '');

/** The private rooms the prices panel shows a photo for, once each, at a viewable size. */
export function roomPhotos(rows: readonly { name: string; url: string }[]): { name: string; url: string }[] {
  const seen = new Set<string>();
  const photos: { name: string; url: string }[] = [];
  for (const row of rows) {
    const url = largePhotoUrl(row.url);
    if (!url || seen.has(url) || !ROOM_NAME.test(row.name) || SHARED_ROOM_TYPE.test(row.name) || PRICE.test(row.name)) continue;
    seen.add(url);
    photos.push({ name: row.name, url });
  }
  return photos;
}

/**
 * A Google photo thumbnail at a size worth viewing: the URL ends in sizing
 * options such as "=w253-h189-k-no", which the image server honours.
 */
export function largePhotoUrl(url: string, width = 1024): string | null {
  if (!/^https:\/\/lh\d\.googleusercontent\.com\//.test(url)) return null;
  return url.replace(/=[\w-]*$/, '') + `=w${width}-k-no`;
}

/** One booking site's offer; freeCancelUntil is "M/D" from "Free cancellation until Oct 27". */
export interface SiteOffer { site: string; nightly: number; url?: string; freeCancelUntil?: string; breakfast?: boolean }

/**
 * Give each offer the link to book it: the panel's "All options" rows are
 * anchors (Google's /travel/lodging/clk redirect to the site's page for the
 * hotel and dates) whose text is the row itself. Sponsored rows are ads and
 * are not matched.
 */
export function attachSiteLinks(offers: readonly SiteOffer[], links: readonly { text: string; url: string }[]): SiteOffer[] {
  const bySite = new Map<string, string>();
  for (const link of links) {
    if (!/\/travel\/lodging\/clk/.test(link.url)) continue;
    const site = parseSiteOffers(`All options\n${link.text}\nVisit site`)[0]?.site;
    if (site && !bySite.has(site)) bySite.set(site, link.url);
  }
  return offers.map(offer => (bySite.has(offer.site) ? { ...offer, url: bySite.get(offer.site) } : offer));
}

/**
 * Each booking site's price in a prices panel's "All options" list (Booking.com,
 * Agoda, Trip.com, the hotel's own site…), cheapest first. A site block runs from
 * its name to "Visit site"; when it shows a struck-through and a member price,
 * the last one is what you pay.
 */
export function parseSiteOffers(panelText: string): SiteOffer[] {
  const lines = panelText.split('\n').map(line => line.trim()).filter(Boolean);
  const start = lines.findIndex(line => /^All options$/i.test(line));
  if (start < 0) return [];
  const best = new Map<string, SiteOffer>();
  let block: string[] = [];
  for (const line of lines.slice(start + 1)) {
    if (/^View more options|^Track this hotel/i.test(line)) break;
    if (!/^Visit site$/i.test(line)) { block.push(line); continue; }
    const prices = block.map(entry => PRICE.exec(entry)).filter((match): match is RegExpExecArray => match !== null);
    const site = block[0];
    if (site && prices.length && !PRICE.test(site)) {
      const nightly = Number(prices.at(-1)![1]!.replace(/,/g, ''));
      // An official-site block reads "<hotel name>" then "Official Site"; label it as such.
      const label = block.some(entry => /^Official Site$/i.test(entry)) ? '官網' : site;
      const terms = block.join(' ');
      const cancel = /Free cancellation until (\w{3}) (\d{1,2})/i.exec(terms);
      const month = cancel ? MONTHS.indexOf(cancel[1]!.slice(0, 1).toUpperCase() + cancel[1]!.slice(1, 3).toLowerCase()) + 1 : 0;
      const offer: SiteOffer = { site: label, nightly,
        ...(month ? { freeCancelUntil: `${month}/${cancel![2]}` } : {}),
        ...(/breakfast/i.test(terms) ? { breakfast: true } : {}) };
      if (nightly < (best.get(label)?.nightly ?? Infinity)) best.set(label, offer);
    }
    block = [];
  }
  return [...best.values()].sort((a, b) => a.nightly - b.nightly);
}

/** A room sold as a smoking room ("Smoking Double Room", "喫煙"); "Non-Smoking" and unlabelled rooms are not. */
export const isSmokingRoom = (name: string) =>
  (/\bsmoking\b/i.test(name) && !/\b(non|no)[- ]?smoking\b/i.test(name)) || (/[喫吸][煙菸]/.test(name) && !/禁[煙菸]/.test(name));

/** A room sold as non-smoking. */
export const isNonSmokingRoom = (name: string) => /\b(non|no)[- ]?smoking\b/i.test(name) || /禁[煙菸]/.test(name);

/** Whether a hotel's listed rooms include one you would not share. */
export function classifyRooms(rooms: readonly RoomOffer[]): RoomCheck {
  if (!rooms.length) return { status: 'unknown' };
  const own = rooms.filter(room => !SHARED_ROOM_TYPE.test(room.name)).sort((a, b) => a.nightly - b.nightly);
  return own.length ? { status: 'private', room: own[0]!, options: own, alsoShared: own.length < rooms.length } : { status: 'shared' };
}

/** Summary over private hotels only; null when the list had none. */
export function summarizeHotels(hotels: readonly HotelListQuote[], checkIn: string, checkOut: string): HotelSummary | null {
  const byPrice = hotels.filter(isPrivateHotel).sort((a, b) => a.nightly - b.nightly);
  if (!byPrice.length) return null;
  const nights = Math.round((Date.parse(`${checkOut}T00:00:00Z`) - Date.parse(`${checkIn}T00:00:00Z`)) / DAY_MS);
  if (!Number.isInteger(nights) || nights < 1) return null;
  return {
    checkIn, checkOut, nights, hotels: byPrice.length,
    cheapest: byPrice[0]!,
    cheapestGood: byPrice.find(hotel => hotel.rating !== null && hotel.rating >= GOOD_RATING) ?? null,
    deals: byPrice.filter(hotel => hotel.badge !== null).length,
  };
}

const PLACE = /^[\p{L}][\p{L}\d .'-]{0,48}$/u; // "Tokyo 23 wards"

// "cheap 3 star hotels in …" makes Google apply its 3-star filter: rooms, not the
// hostel beds Google files under two stars, and the query keeps the stay dates.
const LIST_QUERY = 'cheap 3 star hotels in';

export interface NearbyArea { area: string; label: string; ride: string }

/**
 * Cheaper places to stay a short train ride from a big city. Ride times are
 * rough guides to the city centre, shown so the saving can be weighed.
 */
const NEARBY_AREAS: Record<string, NearbyArea[]> = {
  Tokyo: [
    { area: 'Saitama', label: '埼玉（大宮、浦和）', ride: '到東京站電車約 30–40 分鐘' },
    { area: 'Kawasaki', label: '川崎', ride: '到東京站電車約 20 分鐘' },
    { area: 'Chiba', label: '千葉', ride: '到東京站電車約 40 分鐘' },
  ],
  Osaka: [
    { area: 'Sakai', label: '堺', ride: '到難波電車約 15–20 分鐘' },
    { area: 'Amagasaki', label: '尼崎', ride: '到梅田電車約 10 分鐘' },
  ],
  Kyoto: [{ area: 'Otsu', label: '大津', ride: '到京都站電車約 10 分鐘' }],
  Nagoya: [{ area: 'Gifu', label: '岐阜', ride: '到名古屋站電車約 20 分鐘' }],
  Fukuoka: [{ area: 'Kurume', label: '久留米', ride: '到博多新幹線約 15 分鐘' }],
  Sapporo: [{ area: 'Otaru', label: '小樽', ride: '到札幌站電車約 35 分鐘' }],
};

/**
 * What to search for a destination's hotels. A destination named for its airport or prefecture
 * ("Okinawa") brings hotels an hour from town (2026-10-19: Koza, Uruma); search the city instead.
 */
const SEARCH_AREAS: Record<string, string> = {
  Okinawa: 'Naha', Tokyo: 'Tokyo 23 wards',
  Kochi: 'Kochi Japan', // 2026-12-08: a 高知 deal quoted a home stay in Kochi, India
  Jiaoxi: 'Jiaoxi Taiwan', Beitou: 'Beitou Taipei', Wulai: 'Wulai Taiwan', Tamsui: 'Tamsui Taiwan',
  Jinshan: 'Jinshan Taiwan', Jiufen: 'Jiufen Taiwan', Luodong: 'Luodong Taiwan', Suao: 'Suao Taiwan',
  Yilan: 'Yilan Taiwan', Hualien: 'Hualien Taiwan', Taitung: 'Taitung Taiwan', Penghu: 'Penghu Taiwan',
  Kenting: 'Kenting Taiwan', 'Sun Moon Lake': 'Sun Moon Lake Taiwan', Cingjing: 'Cingjing Taiwan', Alishan: 'Alishan Taiwan',
};
export const searchArea = (city: string) => SEARCH_AREAS[city] ?? city;

/**
 * Where a destination's town is, by the first three digits of Japanese postal codes: Tokyo's 23 wards,
 * Naha, Osaka, Kyoto, Nagoya, Fukuoka and Sapporo cities. A hotel elsewhere is too far to stay without
 * a car or a long train ride; destinations not listed take any hotel.
 */
const CITY_POSTCODES: Record<string, readonly [number, number][]> = {
  Tokyo: [[100, 179]], Okinawa: [[900, 900], [902, 902]], Naha: [[900, 900], [902, 902]], Osaka: [[530, 559]],
  Kyoto: [[600, 616]], Nagoya: [[450, 468]], Fukuoka: [[810, 819]], Sapporo: [[1, 7], [60, 65]],
};

/** Common place names in Chinese; anything else stays as Google wrote it. */
const PLACE_NAMES: Record<string, string> = {
  Chiyoda: '千代田區', Chuo: '中央區', Minato: '港區', Shinjuku: '新宿區', Bunkyo: '文京區', Taito: '台東區', Sumida: '墨田區',
  Koto: '江東區', Shinagawa: '品川區', Meguro: '目黑區', Ota: '大田區', Setagaya: '世田谷區', Shibuya: '澀谷區', Nakano: '中野區',
  Suginami: '杉並區', Toshima: '豐島區', Kita: '北區', Arakawa: '荒川區', Itabashi: '板橋區', Nerima: '練馬區', Adachi: '足立區',
  Katsushika: '葛飾區', Edogawa: '江戶川區', Naha: '那霸', Okinawa: '沖繩市', Uruma: '宇流麻', Ginowan: '宜野灣', Urasoe: '浦添',
  Tomigusuku: '豐見城', Chatan: '北谷', Yomitan: '讀谷', Naniwa: '浪速區', Nishi: '西區', Yodogawa: '淀川區', Tennoji: '天王寺區',
  Higashiosaka: '東大阪', Sakai: '堺', Kawaguchi: '川口', Hachioji: '八王子', Kawasaki: '川崎', Yokohama: '橫濱', Chiba: '千葉',
  Nishinari: '西成區', Higashinari: '東成區', Ikuno: '生野區', Abeno: '阿倍野區', Sumiyoshi: '住吉區', Suminoe: '住之江區',
  Fukushima: '福島區', Miyakojima: '都島區', Joto: '城東區', Konohana: '此花區', Taisho: '大正區', Nishiyodogawa: '西淀川區',
  Higashiyodogawa: '東淀川區', Asahi: '旭區', Tsurumi: '鶴見區', Hirano: '平野區', Amagasaki: '尼崎', Toyonaka: '豐中', Suita: '吹田',
  Shimogyo: '下京區', Nakagyo: '中京區', Higashiyama: '東山區', Minami: '南區', Sakyo: '左京區', Kamigyo: '上京區', Ukyo: '右京區',
  Hakata: '博多區', Naka: '中區', Nakamura: '中村區', Higashi: '東區', Atsuta: '熱田區', Kokurakita: '小倉北區',
  Kasukabe: '春日部', Koshigaya: '越谷', Tokorozawa: '所澤', Funabashi: '船橋', Ichikawa: '市川', Matsudo: '松戶',
  Omiya: '大宮區', Urawa: '浦和區', Mihama: '美濱區', Inage: '稻毛區', Kohoku: '港北區', Saiwai: '幸區',
  // Taiwan townships/districts/cities
  Jiaoxi: '礁溪', Luodong: '羅東', Suao: '蘇澳', Yilan: '宜蘭', Beitou: '北投區', Wulai: '烏來', Tamsui: '淡水',
  Jinshan: '金山', Ruifang: '瑞芳', Wanhua: '萬華區', Zhongshan: '中山區', Datong: '大同區', Zhongzheng: '中正區',
  Xinyi: '信義區', Daan: '大安區', Songshan: '松山區', Shilin: '士林區', Banqiao: '板橋', Taipei: '台北',
  'New Taipei': '新北', Taoyuan: '桃園', Hsinchu: '新竹', Miaoli: '苗栗', Taichung: '台中', Nantou: '南投',
  Yuchi: '魚池', Renai: '仁愛', Chiayi: '嘉義', Tainan: '台南', Kaohsiung: '高雄', Hengchun: '恆春',
  Hualien: '花蓮', Taitung: '台東', Magong: '馬公',
};

const CITY_NAMES: Record<string, string> = {
  Chiba: '千葉', Saitama: '埼玉', Osaka: '大阪', Kyoto: '京都', Fukuoka: '福岡', Sapporo: '札幌', Nagoya: '名古屋', Yokohama: '橫濱',
  Kawasaki: '川崎', Kobe: '神戶', Sendai: '仙台', Hiroshima: '廣島', Sakai: '堺', Kitakyushu: '北九州', Okayama: '岡山',
};

/** A hotel's town or ward from Google's address ("2 Chome-1-29 Uechi, Okinawa, 904-0031, Japan" → 沖繩市) and its postal code. */
export function hotelArea(address: string): { label: string; postcode: number | null } {
  if (/,?\s*Taiwan(?:\s+\d{3,6})?\s*$/i.test(address)) {
    const twPost = /(?:Taiwan\s+(\d{3})|(\d{3})(?:\d{0,3})?,?\s*Taiwan)/i.exec(address);
    const postcode = twPost ? Number(twPost[1] ?? twPost[2]) : null;
    const parts = address.replace(/,?\s*Taiwan(?:\s+\d{3,6})?\s*$/i, '').split(/,\s*/).map(p => p.replace(/\s+\d{3,6}$/, '').trim()).filter(Boolean);
    const districtPart = parts.find(p => /\b(Township|District|City)\b/i.test(p)) ?? parts.at(-1) ?? '';
    const cleaned = districtPart.replace(/\s+(Township|District|City|County)$/i, '').replace(/['’]/g, '').trim();
    return { label: PLACE_NAMES[cleaned] ?? (cleaned || '位置未確認'), postcode };
  }
  const twZh = /^(\d{3,6})?\s*([^\s,，]{2,4}[縣市])([^\s,，]{2,4}[鄉鎮市區])/.exec(address.trim());
  if (twZh) {
    const postcode = twZh[1] ? Number(twZh[1].slice(0, 3)) : null;
    return { label: twZh[3]!.replace(/[鄉鎮]$/, ''), postcode };
  }
  const postal = /(\d{3})-\d{4}/.exec(address);
  // The town comes right before the part holding the postal code: "Naha, Okinawa 900-0032" (that part
  // leads with the prefecture) or "Okinawa, 904-0031" (the code alone).
  const parts = address.replace(/,?\s*Japan\s*$/, '').split(/,\s*/);
  const postalAt = parts.findIndex(part => /\d{3}-\d{4}/.test(part));
  const town = (postalAt > 0 ? parts[postalAt - 1] : parts.at(-1)) ?? '';
  const namedAt = parts.findIndex(part => /\b(City|Ward)$|-(ku|shi)$/i.test(part.trim()));
  const named = namedAt >= 0 ? parts[namedAt]!.trim() : town.trim();
  const place = named.replace(/\s+(City|Ward)$|-(ku|shi)$/i, '');
  const label = PLACE_NAMES[place] ?? place;
  // A city's ward goes with its city: "Chuo Ward, Chiba" is 千葉中央區, not Tokyo's 中央區 (2026-10-19).
  // Tokyo's wards are written "Taito City" and stand alone.
  if (namedAt >= 0 && /\bWard$|-ku$/i.test(named)) {
    const city = (parts[namedAt + 1] ?? '').replace(/\s*\d{3}-\d{4}\s*/, '').trim();
    if (city && !/^\d/.test(city)) return { label: `${CITY_NAMES[city] ?? city}${label}`, postcode: postal ? Number(postal[1]) : null };
  }
  return { label, postcode: postal ? Number(postal[1]) : null };
}

/** Whether a hotel is in its destination's town; true when the destination has no known bounds or the address no postal code. */
export function inTown(city: string, postcode: number | null): boolean {
  const ranges = CITY_POSTCODES[city];
  return !ranges || postcode === null || ranges.some(([low, high]) => postcode >= low && postcode <= high);
}

/**
 * Expected ISO-2 country code for known destinations, used to reject hotels that Google Hotels
 * returns from the scanner's local IP (Taiwan) when "Sort by: Lowest price" or a small city
 * silently drops the search location (2026-11-28: Osaka and Saga returned Taipei Ximending hotels).
 */
const DESTINATION_COUNTRIES: Record<string, string> = {
  // Japan (all cities from CITY_NAMES + nearby areas)
  Tokyo: 'jp', Osaka: 'jp', Nagoya: 'jp', Fukuoka: 'jp', Sapporo: 'jp', Okinawa: 'jp', Naha: 'jp',
  Kyoto: 'jp', Kobe: 'jp', Hiroshima: 'jp', Sendai: 'jp', Kagoshima: 'jp', Kumamoto: 'jp',
  Nagasaki: 'jp', Hakodate: 'jp', Aomori: 'jp', Akita: 'jp', Niigata: 'jp', Toyama: 'jp',
  Okayama: 'jp', Takamatsu: 'jp', Matsuyama: 'jp', Kochi: 'jp', Tokushima: 'jp', Miyazaki: 'jp',
  Oita: 'jp', Saga: 'jp', Kitakyushu: 'jp', Ishigaki: 'jp', Miyakojima: 'jp', Yakushima: 'jp',
  Shizuoka: 'jp', Asahikawa: 'jp', Kushiro: 'jp', Obihiro: 'jp', Wakkanai: 'jp', Fukushima: 'jp',
  Yamagata: 'jp', Tottori: 'jp', Izumo: 'jp', Shirahama: 'jp', Iwakuni: 'jp', Komatsu: 'jp',
  Kanazawa: 'jp', Hanamaki: 'jp', Yonago: 'jp', Ube: 'jp', Memanbetsu: 'jp', Matsumoto: 'jp',
  Kawasaki: 'jp', Yokohama: 'jp', Chiba: 'jp', Saitama: 'jp', Amagasaki: 'jp', Sakai: 'jp',
  // Common East/SE Asia destinations
  Seoul: 'kr', Busan: 'kr', Jeju: 'kr', Daegu: 'kr', Incheon: 'kr',
  Bangkok: 'th', 'Chiang Mai': 'th', Phuket: 'th', Pattaya: 'th',
  Singapore: 'sg', 'Hong Kong': 'hk', Macau: 'mo',
  Hanoi: 'vn', 'Ho Chi Minh City': 'vn', 'Da Nang': 'vn',
  'Kuala Lumpur': 'my', Penang: 'my', Manila: 'ph', Cebu: 'ph', Bali: 'id', Jakarta: 'id',
  // Taiwan (domestic)
  Taipei: 'tw', 'New Taipei': 'tw', Beitou: 'tw', Wulai: 'tw', Tamsui: 'tw', Jinshan: 'tw', Jiufen: 'tw',
  Yilan: 'tw', Jiaoxi: 'tw', Luodong: 'tw', Suao: 'tw', Taoyuan: 'tw', Hsinchu: 'tw', Miaoli: 'tw',
  Taichung: 'tw', Nantou: 'tw', 'Sun Moon Lake': 'tw', Cingjing: 'tw', Chiayi: 'tw', Alishan: 'tw',
  Tainan: 'tw', Kaohsiung: 'tw', Kenting: 'tw', Hualien: 'tw', Taitung: 'tw', Penghu: 'tw',
};

const COUNTRY_CURRENCIES: Record<string, string> = {
  jp: 'JPY', kr: 'KRW', th: 'THB', sg: 'SGD', hk: 'HKD', mo: 'MOP', vn: 'VND', my: 'MYR', ph: 'PHP', id: 'IDR', tw: 'TWD',
};

const TAIWAN_DESTINATION = /\b(taiwan|taipei|new taipei|beitou|wulai|tamsui|jinshan|jiufen|jiaoxi|luodong|suao|taichung|tainan|kaohsiung|hualien|taitung|yilan|kenting|penghu|kinmen|matsu|chiayi|alishan|nantou|sun moon lake|cingjing|hsinchu|keelung|miaoli|taoyuan)\b|台灣|臺灣|台北|臺北|新北|北投|烏來|淡水|金山|九份|礁溪|羅東|蘇澳|台中|臺中|台南|臺南|高雄|花蓮|台東|臺東|宜蘭|墾丁|澎湖|日月潭|清境|阿里山/i;
// Exclude CJK place names that overlap with Japanese wards/cities (台東區=Taito, 板橋區=Itabashi, 高雄=Takao).
const TAIWAN_HOTEL_NAME = /\b(taipei|taiwan|ximen|ximending|wanhua|banqiao|kaohsiung|taichung|tainan|hualien|taitung|yilan|kenting|beitou|tamsui)\b|台北|臺北|台灣|臺灣|西門|萬華|康定館|中和館|花蓮|宜蘭|墾丁|烏來|北投/i;
const TAIWAN_ADDRESS_COUNTRY = /\b(taiwan|taipei|new taipei)\b|台灣|臺灣|台北市|臺北市|新北市/i;
const TAIWAN_TS_LOCATION = /\b(taiwan|taipei|new taipei|wanhua|ximending|datong district|zhongzheng district|zhongshan district|da'?an district|xinyi district|songshan district|banqiao|zhonghe|yonghe|taichung|kaohsiung|tainan|taoyuan|hsinchu|keelung|wulai)\b|台灣|臺灣|台北|臺北|新北|萬華|西門/i;
const NON_JAPAN_COUNTRY = /\b(taiwan|south korea|thailand|vietnam|singapore|hong kong|macau|malaysia|philippines|indonesia|china|india|kerala)\b/i;

/**
 * Parse a hotel's street address from Google Hotels' Overview tab text.
 * Matches Japanese postal addresses first, and only matches Taiwan addresses when formatted as a real
 * street/district address (never bare footer text like "Taiwan" or "New Taiwan Dollar").
 */
export function parseOverviewAddress(panelSlice: string): string | null {
  const jp = /[^\n•]*\d{3}-\d{4},? Japan/.exec(panelSlice)?.[0]?.trim();
  if (jp) return jp;
  const tw = /[^\n•]*(?:District|City|County|Taipei|Taichung|Tainan|Kaohsiung|Taoyuan|市|縣|區)[^\n•]*,\s*Taiwan(?:\s+\d{3,6})?\b/i.exec(panelSlice)?.[0]?.trim();
  return tw ?? null;
}

/**
 * Filter a fetched hotel list for a destination city: returns null when Google returned hotels
 * but every single one was from the wrong country (e.g. local IP fallback), so the caller does not
 * cache an empty list and can retry cleanly.
 */
export function filterHotelsForCity<T extends { name: string; link?: string }>(city: string, hotels: readonly T[]): T[] | null {
  if (!hotels.length) return [];
  const valid = hotels.filter(hotel => !isWrongCountryHotel(city, { name: hotel.name, link: hotel.link }));
  return valid.length > 0 ? valid : null;
}

/**
 * Clean cached picks for a destination city: drops any wrong-country picks and signals `needsRefresh`
 * when a non-empty cache was 100% contaminated by wrong-country fallback hotels.
 */
export function sanitizeCachedPicks<T extends { hotel: { name: string; link?: string }; sites: readonly { url?: string | null }[] }>(
  city: string,
  picks: readonly T[],
  profileUrlFor: (name: string) => string | null = () => null,
): { picks: T[]; needsRefresh: boolean } {
  const clean = picks.filter(pick => !isWrongCountryHotel(city, {
    name: pick.hotel.name,
    link: pick.hotel.link,
    sites: pick.sites,
    profileUrl: profileUrlFor(pick.hotel.name),
  }));
  return { picks: clean, needsRefresh: picks.length > 0 && clean.length === 0 };
}

export function expectedCountryCode(city: string): string | null {
  const trimmed = city.trim();
  if (DESTINATION_COUNTRIES[trimmed]) return DESTINATION_COUNTRIES[trimmed]!;
  const lower = trimmed.toLowerCase();
  for (const [name, code] of Object.entries(DESTINATION_COUNTRIES)) {
    if (name.toLowerCase() === lower) return code;
  }
  return TAIWAN_DESTINATION.test(trimmed) ? 'tw' : null;
}

/** Decode Google Hotels' base64url `ts=` location token into readable text (e.g. "108, Wanhua District, Taipei City" or "/m/0dqyw: Osaka"). */
export function decodeGoogleTsLocation(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const ts = new URL(url).searchParams.get('ts');
    if (!ts) return null;
    const raw = Buffer.from(ts.replace(/-/g, '+').replace(/_/g, '/'), 'base64').toString('utf8');
    const cleaned = raw.replace(/[\x00-\x1f\x7f-\x9f]+/g, ' ').replace(/\s+/g, ' ').trim();
    return cleaned || null;
  } catch {
    return null;
  }
}

/** Unwrap Google Hotels click-redirect URLs (`/travel/lodging/clk?pcurl=...`). */
function unwrapHotelUrl(url: string): URL | null {
  try {
    let parsed = new URL(url);
    if (/(^|\.)google\./i.test(parsed.hostname) && parsed.pathname.includes('/travel/lodging/clk')) {
      const target = parsed.searchParams.get('pcurl') ?? parsed.searchParams.get('url');
      if (target && /^https?:\/\//i.test(target)) parsed = new URL(target);
    }
    return parsed;
  } catch {
    return null;
  }
}

/** Booking.com hotel page country code (`/hotel/tw/...` → `'tw'`, `/hotel/jp/...` → `'jp'`), unwrapping Google click wrappers. */
export function bookingCountryCode(url: string | null | undefined): string | null {
  if (!url) return null;
  const parsed = unwrapHotelUrl(url);
  if (!parsed || !/(^|\.)booking\.com$/i.test(parsed.hostname)) return null;
  const match = /^\/hotel\/([a-z]{2})\//i.exec(parsed.pathname);
  return match ? match[1]!.toLowerCase() : null;
}

/** Hotel's local billing currency embedded in Booking (`xfc=`) or Agoda (`PartnerCurrency=`) partner links. */
export function siteLocalCurrency(url: string | null | undefined): string | null {
  if (!url) return null;
  const parsed = unwrapHotelUrl(url);
  if (!parsed) return null;
  const host = parsed.hostname.toLowerCase();
  if (/(^|\.)booking\.com$/.test(host)) {
    const xfc = parsed.searchParams.get('xfc')?.trim().toUpperCase();
    return xfc && /^[A-Z]{3}$/.test(xfc) ? xfc : null;
  }
  if (/(^|\.)agoda\.com$/.test(host)) {
    const cur = parsed.searchParams.get('PartnerCurrency')?.trim().toUpperCase();
    return cur && /^[A-Z]{3}$/.test(cur) ? cur : null;
  }
  return null;
}

export interface HotelCountryHints {
  name?: string | null;
  address?: string | null;
  link?: string | null;
  sites?: readonly { url?: string | null }[];
  profileUrl?: string | null;
}

/**
 * Whether a hotel clearly belongs to a different country than the requested destination city.
 * Checks Booking `/hotel/<cc>/`, Booking/Agoda local hotel currency (`xfc` / `PartnerCurrency`),
 * Google `ts=` decoded search location, Overview address, and unmistakable Taiwan hotel-name markers.
 */
export function isWrongCountryHotel(city: string, hints: HotelCountryHints): boolean {
  const expected = expectedCountryCode(city);
  const isTaiwanDest = expected === 'tw' || TAIWAN_DESTINATION.test(city);
  const expectedCurrency = expected ? COUNTRY_CURRENCIES[expected] ?? null : null;

  const urls = [hints.profileUrl, hints.link, ...(hints.sites ?? []).map(site => site.url)];
  for (const url of urls) {
    if (!url) continue;
    const cc = bookingCountryCode(url);
    if (cc) {
      if (expected && cc !== expected) return true;
      if (!isTaiwanDest && cc === 'tw') return true;
    }
    const localCurrency = siteLocalCurrency(url);
    if (localCurrency) {
      if (expectedCurrency && localCurrency !== expectedCurrency) return true;
      if (!isTaiwanDest && localCurrency === 'TWD') return true;
    }
    const unwrapped = unwrapHotelUrl(url);
    if (!isTaiwanDest && unwrapped && /\.tw$/i.test(unwrapped.hostname) && /taipei|taiwan|ximen/i.test(unwrapped.pathname)) {
      return true;
    }
  }

  const tsLoc = decodeGoogleTsLocation(hints.link);
  if (tsLoc) {
    if (!isTaiwanDest && TAIWAN_TS_LOCATION.test(tsLoc)) return true;
    if (expected === 'jp' && NON_JAPAN_COUNTRY.test(tsLoc)) return true;
  }

  if (hints.address) {
    if (!isTaiwanDest && TAIWAN_ADDRESS_COUNTRY.test(hints.address)) return true;
    if (expected === 'jp' && NON_JAPAN_COUNTRY.test(hints.address)) return true;
  }

  if (hints.name && !isTaiwanDest && TAIWAN_HOTEL_NAME.test(hints.name)) {
    return true;
  }

  return false;
}

export function nearbyAreas(city: string): NearbyArea[] {
  return NEARBY_AREAS[city] ?? [];
}

export function buildHotelSearchUrl(params: { city: string; checkIn: string; checkOut: string; currency: string; country: string }): string {
  if (!PLACE.test(params.city) || !/^\d{4}-\d{2}-\d{2}$/.test(params.checkIn) || !/^\d{4}-\d{2}-\d{2}$/.test(params.checkOut)) {
    throw new Error('Invalid hotel search');
  }
  const url = new URL('https://www.google.com/travel/search');
  url.searchParams.set('q', `${LIST_QUERY} ${searchArea(params.city)} from ${params.checkIn} to ${params.checkOut}`);
  url.searchParams.set('hl', 'en');
  url.searchParams.set('curr', params.currency);
  url.searchParams.set('gl', params.country);
  return url.toString();
}

/**
 * Google Hotels search for a stay, in Chinese, optionally led by one hotel.
 * Google only applies the dates when the query starts "hotels in <city> from
 * … to …"; a query that starts with a hotel name opens with default dates.
 */
export function buildHotelNameUrl(params: { name?: string; city: string; checkIn: string; checkOut: string; currency: string; country?: string; language?: string }): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(params.checkIn) || !/^\d{4}-\d{2}-\d{2}$/.test(params.checkOut)) throw new Error('Invalid hotel dates');
  const url = new URL('https://www.google.com/travel/search');
  // One hotel: "hotels in" keeps it first. The whole list: the same cheap 3-star search the tool used.
  const query = params.name ? `hotels in ${searchArea(params.city)} from ${params.checkIn} to ${params.checkOut} ${params.name.slice(0, 120)}`
    : `${LIST_QUERY} ${searchArea(params.city)} from ${params.checkIn} to ${params.checkOut}`;
  url.searchParams.set('q', query);
  url.searchParams.set('hl', params.language ?? 'zh-TW');
  url.searchParams.set('curr', params.currency);
  if (params.country) url.searchParams.set('gl', params.country);
  return url.toString();
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** How the page's date inputs render an ISO date, e.g. "Sun, Nov 1" contains "Nov 1". */
export function dateInputLabel(isoDate: string): string {
  const [, month, day] = isoDate.split('-').map(Number);
  return `${MONTHS[month! - 1]} ${day}`;
}
