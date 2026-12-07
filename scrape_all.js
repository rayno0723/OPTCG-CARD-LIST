import fs from 'node:fs/promises';
import path from 'node:path';
import * as cheerio from 'cheerio';

const BASE_URL = 'https://asia-tc.onepiece-cardgame.com/cardlist/';
const HEADERS = {
  'User-Agent':
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// 系列名稱：官網 <option> 內含轉義的 <br class="spInline">，取純文字後把標籤換成空白
function cleanSeriesTitle(raw) {
  return String(raw || '')
    .replace(/<br\s*[^>]*>/gi, ' ')
    .replace(/<[^>]+>/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function cleanText($, parentEl, selector) {
  const target = parentEl.find(selector).clone();
  if (!target.length) return '';
  target.find('h3').remove();
  return target.text().replace(/\s+/g, ' ').trim();
}

async function fetchAllSeriesList() {
  const res = await fetch(BASE_URL, { headers: HEADERS });
  if (!res.ok) throw new Error(`無法讀取首頁: ${res.status}`);
  const html = await res.text();
  const $ = cheerio.load(html);
  const seriesList = [];

  $('select#series option').each((_, el) => {
    const id = $(el).attr('value')?.trim();
    // .text() 會解碼 &amp; 等實體，再由 cleanSeriesTitle 移除 <br> 等標籤
    const title = cleanSeriesTitle($(el).text());
    if (id && /^\d+$/.test(id)) {
      seriesList.push({ id, title });
    }
  });
  return seriesList;
}

async function scrapeSingleSeries(series) {
  const targetUrl = `${BASE_URL}?series=${series.id}`;
  console.log(`正在抓取 [${series.id}] ${series.title}`);
  const res = await fetch(targetUrl, { headers: HEADERS });
  if (!res.ok) return [];

  const html = await res.text();
  const $ = cheerio.load(html);
  const cardModals = $('dl.modalCol');
  const seriesCards = [];

  for (let i = 0; i < cardModals.length; i++) {
    const dl = cardModals.eq(i);
    const cardUid = dl.attr('id') || `${series.id}_unknown_${i + 1}`;
    const infoSpans = dl.find('.infoCol span').map((_, el) => $(el).text().trim()).get();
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
      // 2. 補上對應的本地圖片路徑格式
      local_image: fullImgUrl ? `images/${cardUid}.png` : '',
    });
  }
  return seriesCards;
}

/**
 * 專門解析官網 .attribute 區塊的屬性文字（相容文字節點、img alt 與檔名）
 */
function parseAttribute($, dl) {
  const attrBox = dl.find('.attribute').clone();
  if (!attrBox.length) return '-';
  attrBox.find('h3').remove();

  // 1. 優先讀取純文字（例如 <i>打</i> 或直接寫在 div 內的文字）
  const directText = attrBox.text().replace(/\s+/g, '').trim();
  if (directText && directText !== '-') return directText;

  // 2. 若文字藏在 <img> 的 alt 屬性中
  const img = attrBox.find('img');
  const altText = img.attr('alt')?.trim();
  if (altText) return altText;

  // 3. 保底方案：從圖檔檔名反推（例如 ico_type01.png -> 打）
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

async function main() {
  const allSeriesList = await fetchAllSeriesList();
  console.log(`偵測到 ${allSeriesList.length} 個系列`);

  const allCardsMap = new Map();
  for (const series of allSeriesList) {
    const cards = await scrapeSingleSeries(series);
    for (const card of cards) {
      if (!allCardsMap.has(card.uid)) {
        allCardsMap.set(card.uid, card);
      }
    }
    await sleep(500);
  }

  const uniqueCards = Array.from(allCardsMap.values());
  // 3. 加上 null, 2 讓輸出的 JSON 具備 2 空格縮排排版
  await fs.writeFile('all_cards.json', JSON.stringify(uniqueCards, null, 2), 'utf-8');
  console.log(`完成！共寫入 ${uniqueCards.length} 張卡片至 all_cards.json`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
