import fs from 'node:fs/promises';
import * as cheerio from 'cheerio';

const BASE_URL = 'https://asia-tc.onepiece-cardgame.com/cardlist/';
const HEADERS = {
  'User-Agent':
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
  'Referer': BASE_URL,
  'Origin': 'https://asia-tc.onepiece-cardgame.com',
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * 清理欄位文字：移除 <h3> 標題，保留 <br> 換行，空值統一回傳 "-"
 */
function cleanText($, parentEl, selector, preserveNewlines = false) {
  const target = parentEl.find(selector).clone();
  if (!target.length) return '-';
  target.find('h3').remove();

  if (preserveNewlines) {
    target.find('br').replaceWith('\n');
    const lines = target
      .text()
      .split('\n')
      .map((line) => line.replace(/[ \t]+/g, ' ').trim())
      .filter(Boolean);
    return lines.length > 0 ? lines.join('\n') : '-';
  }

  const text = target.text().replace(/\s+/g, ' ').trim();
  return text || '-';
}

/**
 * 帶重試機制的 fetch
 */
async function fetchWithRetry(url, options = {}, retries = 3) {
  for (let attempt = 1; attempt <= retries; attempt++) {
    try {
      const res = await fetch(url, options);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return await res.text();
    } catch (err) {
      if (attempt === retries) throw err;
      console.warn(`請求失敗 (${err.message})，1.5 秒後進行第 ${attempt + 1} 次重試...`);
      await sleep(1500);
    }
  }
}

async function fetchAllSeriesList() {
  const html = await fetchWithRetry(BASE_URL, {
    method: 'GET',
    headers: HEADERS,
  });
  const $ = cheerio.load(html);
  const seriesList = [];

  $('select#series option').each((_, el) => {
    const id = $(el).attr('value')?.trim();
    const title = $(el).text().replace(/\s+/g, ' ').trim();
    if (id && /^\d+$/.test(id)) {
      seriesList.push({ id, title });
    }
  });
  return seriesList;
}

async function scrapeSingleSeries(series) {
  console.log(`正在抓取 [${series.id}] ${series.title}`);

  // 關鍵修正：官網篩選系列必須使用 POST 傳送 application/x-www-form-urlencoded 表單
  const formBody = new URLSearchParams({
    freewords: '',
    series: series.id,
  });

  const html = await fetchWithRetry(BASE_URL, {
    method: 'POST',
    headers: {
      ...HEADERS,
      'Content-Type': 'application/x-www-form-urlencoded',
    },
    body: formBody.toString(),
  });

  const $ = cheerio.load(html);
  const cardModals = $('dl.modalCol');
  const seriesCards = [];

  for (let i = 0; i < cardModals.length; i++) {
    const dl = cardModals.eq(i);
    const cardUid = dl.attr('id')?.trim() || `${series.id}_unknown_${i + 1}`;
    const infoSpans = dl.find('.infoCol span').map((_, el) => $(el).text().trim()).get();
    const [cardNo = '', rarity = '-', cardType = ''] = infoSpans;

    const imgTag = dl.find('.frontCol img');
    const rawImgSrc = imgTag.attr('data-src') || imgTag.attr('src') || '';
    const fullImgUrl = rawImgSrc ? new URL(rawImgSrc, BASE_URL).href : '';

    seriesCards.push({
      series_id: series.id,
      series_title: series.title,
      uid: cardUid,
      card_no: cardNo || cardUid.split('_')[0],
      name: cleanText($, dl, '.cardName'),
      rarity: rarity || '-',
      type: cardType || '-',
      color: cleanText($, dl, '.color'),
      cost_or_life: cleanText($, dl, '.cost'),
      attribute: parseAttribute($, dl),
      power: cleanText($, dl, '.power'),
      counter: cleanText($, dl, '.counter'),
      block: cleanText($, dl, '.block'),
      feature: cleanText($, dl, '.feature'),
      effect: cleanText($, dl, '.text', true),
      trigger: cleanText($, dl, '.trigger', true),
      get_info: cleanText($, dl, '.getInfo'),
      image_url: fullImgUrl,
      local_image: '',
    });
  }

  console.log(`  -> 取得 ${seriesCards.length} 張卡片`);
  return seriesCards;
}

/**
 * 專門解析官網 .attribute 區塊的屬性文字（相容文字節點、img alt 與檔名）
 */
function parseAttribute($, dl) {
  const attrBox = dl.find('.attribute').clone();
  if (!attrBox.length) return '-';
  attrBox.find('h3').remove();

  const directText = attrBox.text().replace(/\s+/g, '').trim();
  if (directText && directText !== '-') return directText;

  const img = attrBox.find('img');
  const altText = img.attr('alt')?.trim();
  if (altText) return altText;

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

  if (allSeriesList.length === 0) {
    throw new Error('未能從官網取得任何系列清單，請檢查網路連線或官網結構是否變更');
  }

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
  if (uniqueCards.length === 0) {
    throw new Error('抓取結果為 0 張卡片，中止寫入以避免覆蓋現有 all_cards.json');
  }

  await fs.writeFile('all_cards.json', JSON.stringify(uniqueCards, null, 2), 'utf-8');
  console.log(`完成！共寫入 ${uniqueCards.length} 張卡片至 all_cards.json`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
