// 禁止・限制卡表爬蟲 → banlist.json
//
// 官網結構（2026-12 確認）：https://asia-tc.onepiece-cardgame.com/news/restriction.html
// - 上半段是「本次追加」的公告（只列新增的卡），會跟下方總表重複，不能用。
// - 總表在 <h3>已指定為禁止．限制的卡牌</h3> 所在的 .row 區塊內，依文件順序：
//   <h4>禁止卡牌</h4> → <li><a>卡號 卡名</a></li>…
//   <h4>限制卡牌</h4><p>只可以在牌組中放入1張的卡牌。</p> → 同上（沒有時寫「無指定卡牌」）
//   <h4>禁止組合</h4> → 每組一個 .text-area：<div>卡牌A</div><a>…</a> <div>卡牌B</div><a>…</a>
// - 「*含異圖卡」：同卡號的異圖一律適用，前端用卡號比對即可。
import fs from 'node:fs';
import * as cheerio from 'cheerio';

const OUT = process.env.OUT || 'banlist.json';
const URL_BANLIST = 'https://asia-tc.onepiece-cardgame.com/news/restriction.html';
const HEADERS = {
  'User-Agent':
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
};
const CODE_RE = /([A-Z]{1,3}\d{0,2}-\d{3})\s*(.*)/;
const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();

export function parseBanlist(html) {
  const $ = cheerio.load(html);
  const result = { banned: [], limited: [], pairs: [], published: '' };
  const pub = clean($('main').text()).match(/(\d{4})\.(\d{1,2})\.(\d{1,2})\s*公告/);
  if (pub) result.published = `${pub[1]}-${pub[2].padStart(2, '0')}-${pub[3].padStart(2, '0')}`;

  const h3 = $('h3').filter((_, el) => /已指定為禁止/.test($(el).text())).first();
  if (!h3.length) throw new Error('找不到「已指定為禁止．限制的卡牌」區塊，官網結構可能已變更');
  const root = h3.closest('.row').length ? h3.closest('.row') : h3.parent().parent();

  let section = '';
  let limitQty = 1;
  let pair = null;
  let side = '';
  root.find('h4, p, div, a').each((_, el) => {
    const tag = el.tagName.toLowerCase();
    const node = $(el);
    const text = clean(node.text());
    if (tag === 'h4') {
      if (/組合/.test(text)) section = 'pair';
      else if (/限制/.test(text)) section = 'limited';
      else if (/禁止/.test(text)) section = 'banned';
      else section = '';
      pair = null;
      return;
    }
    if (tag === 'p') {
      const m = section === 'limited' && text.match(/放入\s*(\d+)\s*張/);
      if (m) limitQty = Number(m[1]);
      return;
    }
    if (tag === 'div') {
      if (section !== 'pair' || node.children().length) return;
      if (/^卡牌\s*A$/.test(text)) {
        pair = { a: [], b: [] };
        result.pairs.push(pair);
        side = 'a';
      } else if (/^卡牌\s*B$/.test(text)) side = 'b';
      return;
    }
    // <a>
    const m = text.match(CODE_RE);
    if (!m || !section) return;
    const entry = { card_no: m[1], name: clean(m[2]) };
    if (section === 'banned') result.banned.push(entry);
    else if (section === 'limited') result.limited.push({ ...entry, max: limitQty });
    else if (section === 'pair' && pair) pair[side].push(entry);
  });
  return result;
}

async function main() {
  const res = await fetch(URL_BANLIST, { headers: HEADERS });
  if (!res.ok) throw new Error(`禁限頁讀取失敗：HTTP ${res.status}`);
  const data = parseBanlist(await res.text());
  if (data.banned.length + data.limited.length + data.pairs.length === 0) {
    throw new Error('禁限頁沒有解析到任何卡片，官網結構可能已變更');
  }
  const out = { source: URL_BANLIST, ...data };
  fs.writeFileSync(OUT, JSON.stringify(out, null, 1) + '\n', 'utf-8');
  console.log(`已寫入 ${OUT}：禁止 ${data.banned.length}、限制 ${data.limited.length}、禁止組合 ${data.pairs.length} 組`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
