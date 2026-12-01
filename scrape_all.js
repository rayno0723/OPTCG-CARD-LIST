import fs from 'node:fs/promises';
import * as cheerio from 'cheerio';

const BASE_URL = 'https://asia-tc.onepiece-cardgame.com/cardlist/';
const MIN_CARDS_THRESHOLD = 1000; // 安全門檻：若抓到的總卡片數低於此數量，視為被阻擋或異常，拒絕覆蓋舊檔

// 模擬真實繁體中文瀏覽器標頭，降低被 WAF / 防火牆誤判的機率
const HEADERS = {
  'User-Agent':
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
  Accept:
    'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
  'Accept-Language': 'zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7',
  Referer: 'https://asia-tc.onepiece-cardgame.com/cardlist/',
  'Cache-Control': 'no-cache',
};

// 隨機延遲函式（預設 800 ~ 1600 毫秒），模擬真人操作節奏
const randomSleep = (minMs = 800, maxMs = 1600) => {
  const delay = Math.floor(Math.random() * (maxMs - minMs + 1)) + minMs;
  return new Promise((resolve) => setTimeout(resolve, delay));
};

// 清除官網殘留的 HTML 標籤（如 <br class="spInline">）與多餘空白
function stripHtmlTags(str) {
  if (!str) return '';
  return String(str)
    .replace(/<br\s*[^>]*\/?>/gi, ' ')
    .replace(/<[^>]+>/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function cleanText($, parentEl, selector) {
  const target = parentEl.find(selector).clone();
  if (!target.length) return '';
  target.find('h3').remove();
  return stripHtmlTags(target.text());
}

/**
 * 解析官網 .attribute 區塊的屬性文字（相容文字節點、img alt 與檔名反推）
 */
function parseAttribute($, dl) {
  const attrBox = dl.find('.attribute').clone();
  if (!attrBox.length) return '-';
  attrBox.find('h3').remove();

  // 1. 優先讀取純文字
  const directText = attrBox.text().replace(/\s+/g, '').trim();
  if (directText && directText !== '-') return directText;

  // 2. 若文字藏在 <img> 的 alt 屬性中
  const img = attrBox.find('img');
  const altText = img.attr('alt')?.trim();
  if (altText) return altText;

  // 3. 保底方案：從圖檔檔名反推
  const src = img.attr('src') || '';
  const iconMap = {
    type01: '打',
    type02: '斬',
    type03: '特',
    type04: '射',
    type05: '知',
  };
  for (const [key, label] of Object.entries(iconMap)) {
    if (src.includes(key)) return label;
  }

  return '-';
}

async function fetchAllSeriesList() {
  const res = await fetch(BASE_URL, { headers: HEADERS });
  if (!res.ok) {
    throw new Error(`無法讀取首頁（可能遭阻擋或網站維護中），HTTP 狀態碼: ${res.status}`);
  }
  const html = await res.text();
  const $ = cheerio.load(html);
  const seriesList = [];

  $('select#series option').each((_, el) => {
    const id = $(el).attr('value')?.trim();
    const title = stripHtmlTags($(el).text());
    if (id && /^\d+$/.test(id)) {
      seriesList.push({ id, title });
    }
  });
  return seriesList;
}

async function scrapeSingleSeries(series) {
  const targetUrl = `${BASE_URL}?series=${series.id}`;
  console.log(`正在抓取 [${series.id}] ${series.title}`);

  const res = await fetch(targetUrl, {
    headers: {
      ...HEADERS,
      Referer: BASE_URL,
    },
  });

  if (!res.ok) {
    console.warn(`⚠ 系列 [${series.id}] 讀取失敗 (HTTP ${res.status})，跳過此系列`);
    return [];
  }

  const html = await res.text();
  const $ = cheerio.load(html);
  const cardModals = $('dl.modalCol');
  const seriesCards = [];

  for (let i = 0; i < cardModals.length; i++) {
    const dl = cardModals.eq(i);
    const cardUid = dl.attr('id') || `${series.id}_unknown_${i + 1}`;
    const infoSpans = dl
      .find('.infoCol span')
      .map((_, el) => $(el).text().trim())
      .get();
    const [cardNo = '', rarity = '', cardType = ''] = infoSpans;

    const imgTag = dl.find('.frontCol img');
    const rawImgSrc = imgTag.attr('data-src') || imgTag.attr('src') || '';
    const fullImgUrl = rawImgSrc ? new URL(rawImgSrc, BASE_URL).href : '';

    seriesCards.push({
      series_id: series.id,
      series_title: series.title,
      uid: cardUid,
      card_no: cardNo,
      name: cleanText($, dl, '.cardName'),
      rarity,
      type: cardType,
      color: cleanText($, dl, '.color'),
      cost_or_life: cleanText($, dl, '.cost'),
      attribute: parseAttribute($, dl),
      power: cleanText($, dl, '.power'),
      counter: cleanText($, dl, '.counter'),
      block: cleanText($, dl, '.block'),
      feature: cleanText($, dl, '.feature'),
      effect: cleanText($, dl, '.text'),
      trigger: cleanText($, dl, '.trigger'),
      get_info: cleanText($, dl, '.getInfo'),
      image_url: fullImgUrl,
      local_image: '',
    });
  }
  return seriesCards;
}

async function main() {
  const allSeriesList = await fetchAllSeriesList();
  console.log(`偵測到 ${allSeriesList.length} 個系列`);

  if (allSeriesList.length === 0) {
    throw new Error('未偵測到任何卡包系列，可能遭遇防爬蟲驗證頁面，中止寫入以保護現有資料！');
  }

  const allCardsMap = new Map();
  for (const series of allSeriesList) {
    const cards = await scrapeSingleSeries(series);
    for (const card of cards) {
      if (!allCardsMap.has(card.uid)) {
        allCardsMap.set(card.uid, card);
      }
    }
    await randomSleep(800, 1600);
  }

  const uniqueCards = Array.from(allCardsMap.values());

  // 防空資料覆蓋保護檢查
  if (uniqueCards.length < MIN_CARDS_THRESHOLD) {
    throw new Error(
      `安全保護觸發：本次僅抓取到 ${uniqueCards.length} 張卡片（低於安全門檻 ${MIN_CARDS_THRESHOLD} 張），已取消寫入，保留原有 all_cards.json！`
    );
  }

  await fs.writeFile('all_cards.json', JSON.stringify(uniqueCards), 'utf-8');
  console.log(`完成！通過安全檢查，共寫入 ${uniqueCards.length} 張卡片至 all_cards.json`);
}

main().catch((err) => {
  console.error('❌ 爬蟲執行中止：', err.message);
  process.exit(1);
});
