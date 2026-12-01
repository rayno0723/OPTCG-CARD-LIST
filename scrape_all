import fs from 'node:fs/promises';
import path from 'node:path';
import * as cheerio from 'cheerio';

const BASE_URL = 'https://asia-tc.onepiece-cardgame.com/cardlist/';
const HEADERS = {
  'User-Agent':
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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
    const title = $(el).text().trim();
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
      attribute: cleanText($, dl, '.attribute i') || cleanText($, dl, '.attribute'),
      power: cleanText($, dl, '.power'),
      counter: cleanText($, dl, '.counter'),
      block: cleanText($, dl, '.block'),
      feature: cleanText($, dl, '.feature'),
      effect: cleanText($, dl, '.text'),
      trigger: cleanText($, dl, '.trigger'),
      get_info: cleanText($, dl, '.getInfo'),
      image_url: fullImgUrl,
      local_image: '', // 線上版留空，讓前端直接載入官方 image_url
    });
  }
  return seriesCards;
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
  await fs.writeFile('all_cards.json', JSON.stringify(uniqueCards), 'utf-8');
  console.log(`完成！共寫入 ${uniqueCards.length} 張卡片至 all_cards.json`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
