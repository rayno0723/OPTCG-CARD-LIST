// 產生 version.json：依 all_cards.json / qa.json / banlist.json 內容雜湊決定版本，前端據此讓瀏覽器快取失效。
// 資料沒變時保留原本的 version.json（不更新時間），避免產生無意義的 commit。
import fs from 'node:fs';
import crypto from 'node:crypto';

const read = (p) => (fs.existsSync(p) ? fs.readFileSync(p) : null);
const hashOf = (buf) => (buf ? crypto.createHash('sha256').update(buf).digest('hex').slice(0, 12) : 'none');
const countOf = (buf) => {
  if (!buf) return 0;
  try {
    const data = JSON.parse(buf.toString('utf-8'));
    if (Array.isArray(data)) return data.length;
    return (data.items || data.cards || []).length;
  } catch {
    return 0;
  }
};

const cards = read('all_cards.json');
const qa = read('qa.json');
const cardsHash = hashOf(cards);
const qaHash = hashOf(qa);
const banHash = hashOf(read('banlist.json'));
const hash = crypto.createHash('sha256').update(`${cardsHash}:${qaHash}:${banHash}`).digest('hex').slice(0, 12);

let prev = {};
try { prev = JSON.parse(fs.readFileSync('version.json', 'utf-8')); } catch {}
if (prev.cards_hash === cardsHash && prev.qa_hash === qaHash && prev.banlist_hash === banHash) {
  console.log(`version.json 未變更（${prev.db_version}）`);
  process.exit(0);
}

const now = new Date();
const stamp = now.toISOString().replace(/[-:]/g, '').replace('T', '.').slice(0, 13); // YYYYMMDD.HHMM
const sha = (process.env.GITHUB_SHA || 'local').slice(0, 7);
const buildVersion = `${stamp}-${sha}`;
const ver = {
  build_version: buildVersion,
  db_version: `${buildVersion}-${hash}`,
  version: buildVersion,
  hash,
  cards_hash: cardsHash,
  qa_hash: qaHash,
  banlist_hash: banHash,
  count: countOf(cards),
  qa_count: countOf(qa),
  updated_at: now.toISOString(),
};
fs.writeFileSync('version.json', JSON.stringify(ver, null, 2) + '\n', 'utf-8');
console.log(`已寫入 version.json：${ver.db_version}（卡片 ${ver.count} 張、判例 ${ver.qa_count} 筆）`);
