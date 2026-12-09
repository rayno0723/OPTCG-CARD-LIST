/* OPTCG 卡牌資料庫 Service Worker：離線快取
 * - 網頁本體 / 卡表 / 判例：網路優先，斷網才用快取（每天更新的資料不會被舊快取卡住）
 * - 卡圖：快取優先（瀏覽過的卡圖會存在手機，離線也能看），上限 IMAGE_LIMIT 張
 * - 外部函式庫（QR Code）：先回快取、背景更新
 * SW_VERSION 由 deploy-pages.yml 部署時自動寫入，每次部署都會讓瀏覽器安裝新版 SW。
 */
const SW_VERSION = '{{BUILD_VERSION}}';
const SHELL_CACHE = 'optcg-shell-' + SW_VERSION;
const DATA_CACHE = 'optcg-data-v1';
const IMAGE_CACHE = 'optcg-images-v1';
const LIB_CACHE = 'optcg-libs-v1';
const KEEP = [SHELL_CACHE, DATA_CACHE, IMAGE_CACHE, LIB_CACHE];
const IMAGE_LIMIT = 3000;

const SHELL_FILES = [
  './',
  './index.html',
  './manifest.json',
  './icons/icon-192.png',
  './icons/icon-512.png',
];
const DATA_FILES = ['all_cards.json', 'qa.json', 'banlist.json', 'version.json'];
const IMAGE_HOSTS = ['wsrv.nl', 'onepiece-cardgame.com'];
const LIB_HOSTS = ['cdn.jsdelivr.net'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_FILES.map((u) => new Request(u, { cache: 'reload' }))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(
        names.filter((n) => n.startsWith('optcg-') && !KEEP.includes(n)).map((n) => caches.delete(n))
      ))
      .then(() => self.clients.claim())
  );
});

// 去掉 ?t= / ?v= 之類防快取參數，讓同一個檔案只存一份
function stripQuery(url) {
  const u = new URL(url);
  u.search = '';
  u.hash = '';
  return u.toString();
}

// 網路優先；收訊不好時等 timeoutMs 仍沒回應就先回快取，網路回來後在背景更新快取
async function networkFirst(request, cacheName, cacheKey, timeoutMs = 0) {
  const cache = await caches.open(cacheName);
  const fromCache = async () =>
    (await cache.match(cacheKey)) || (await caches.match(cacheKey, { ignoreSearch: true }));

  const network = fetch(request).then(async (res) => {
    if (res && res.ok) await cache.put(cacheKey, res.clone());
    return res;
  });

  if (timeoutMs > 0) {
    const timer = new Promise((resolve) => setTimeout(resolve, timeoutMs, 'timeout'));
    const first = await Promise.race([network.catch(() => 'error'), timer]);
    if (first !== 'timeout' && first !== 'error') return first;
    const cached = await fromCache();
    if (cached) return cached;
    return network; // 沒有快取就繼續等網路
  }

  try {
    return await network;
  } catch (err) {
    const cached = await fromCache();
    if (cached) return cached;
    throw err;
  }
}

async function trimCache(cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length <= maxEntries) return;
  await Promise.all(keys.slice(0, keys.length - maxEntries).map((k) => cache.delete(k)));
}

async function imageCacheFirst(request) {
  const cache = await caches.open(IMAGE_CACHE);
  const cached = await cache.match(request.url);
  if (cached) return cached;

  let res;
  // wsrv.nl 支援 CORS：用 cors 模式抓，存下的是一般回應（不會被當成佔空間的 opaque 回應）
  if (new URL(request.url).hostname.endsWith('wsrv.nl')) {
    try {
      res = await fetch(request.url, { mode: 'cors', credentials: 'omit', referrerPolicy: 'no-referrer' });
      if (!res.ok) res = undefined;
    } catch (_) { res = undefined; }
  }
  if (!res) res = await fetch(request);

  if (res && (res.ok || res.type === 'opaque')) {
    cache.put(request.url, res.clone()).then(() => trimCache(IMAGE_CACHE, IMAGE_LIMIT)).catch(() => {});
  }
  return res;
}

async function staleWhileRevalidate(request, cacheName) {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((res) => {
      if (res && (res.ok || res.type === 'opaque')) cache.put(request, res.clone());
      return res;
    })
    .catch(() => cached);
  return cached || network;
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);

  // 網頁本體：網路優先，離線時回傳快取的 index.html
  if (request.mode === 'navigate' && url.origin === self.location.origin) {
    event.respondWith(
      networkFirst(request, SHELL_CACHE, new URL('./index.html', self.registration.scope).toString(), 4000)
    );
    return;
  }

  if (url.origin === self.location.origin) {
    const file = url.pathname.split('/').pop();
    // 卡表 / 判例：一律先抓網路最新版，斷網才用上次成功的版本
    if (DATA_FILES.includes(file)) {
      event.respondWith(networkFirst(request, DATA_CACHE, stripQuery(request.url), 8000));
      return;
    }
    // 其他同源靜態檔（manifest、圖示…）
    event.respondWith(networkFirst(request, SHELL_CACHE, stripQuery(request.url)));
    return;
  }

  if (request.destination === 'image' && IMAGE_HOSTS.some((h) => url.hostname.endsWith(h))) {
    event.respondWith(imageCacheFirst(request));
    return;
  }

  if (LIB_HOSTS.includes(url.hostname)) {
    event.respondWith(staleWhileRevalidate(request, LIB_CACHE));
  }
});
