import argparse
import hashlib
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Set
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

ENTRY_URL = "https://asia-tc.onepiece-cardgame.com/rules/qa.php?tab=cardqa"

CARD_NO_PATTERN = re.compile(
    r"\b(?:OP|EB|PRB|ST|P)[-\s]?\d{1,3}[-_]\d{1,4}(?:_[A-Z0-9]+)?\b",
    re.IGNORECASE,
)
QA_NUM_PATTERN = re.compile(r"\b(\d{3,6})\b")
DATE_PATTERN = re.compile(r"\b(20\d{2}[./-]\d{1,2}[./-]\d{1,2})\b")


def make_soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def normalize_card_no(raw: str) -> str:
    s = re.sub(r"\s+", "", (raw or "").upper())
    s = re.sub(r"^(OP|EB|PRB|ST|P)[-_]?(\d+)[-_]?(\d+)", r"\1\2-\3", s)
    return s


def strip_variant_suffix(card_no: str) -> str:
    norm = normalize_card_no(card_no)
    return re.sub(r"(?:_P\d+|_R\d+|_ALT|_PARALLEL)$", "", norm, flags=re.IGNORECASE)


def fetch_with_requests(url: str, referer: str = ENTRY_URL, retries: int = 3) -> str:
    sess = requests.Session()
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        "Referer": referer,
    }
    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            resp = sess.get(url, headers=headers, timeout=25)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.2 * attempt)
    raise RuntimeError(f"requests 抓取失敗 {url}: {last_err}")


class BrowserFetcher:
    def __init__(self, headless: bool = True):
        self.headless = headless
        self._pw = None
        self._browser = None
        self._page = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        ctx = self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="zh-TW",
        )
        self._page = ctx.new_page()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()

    def expand_all(self):
        try:
            self._page.evaluate(
                """() => {
                    document.querySelectorAll('details').forEach(d => d.open = true);
                    document.querySelectorAll('[aria-expanded="false"]').forEach(el => {
                        try { el.click(); } catch (e) {}
                    });
                }"""
            )
            self._page.wait_for_timeout(500)
        except Exception:
            pass

    def get_html(self, url: str, wait_ms: int = 2000) -> str:
        self._page.goto(url, wait_until="domcontentloaded", timeout=35000)
        try:
            self._page.wait_for_load_state("networkidle", timeout=12000)
        except Exception:
            pass
        self._page.wait_for_timeout(wait_ms)
        self.expand_all()
        return self._page.content()


def get_page_html(
    url: str, engine: str, browser: Optional[BrowserFetcher], referer: str = ENTRY_URL
) -> str:
    if engine == "playwright":
        assert browser is not None
        return browser.get_html(url)
    if engine == "requests":
        return fetch_with_requests(url, referer=referer)

    try:
        html = fetch_with_requests(url, referer=referer)
        if len(html) > 2000 and ("Q&A" in html or "qa" in html.lower()):
            return html
    except Exception:
        pass

    if browser is not None:
        return browser.get_html(url)
    with BrowserFetcher(headless=True) as temp_b:
        return temp_b.get_html(url)


def extract_set_links(entry_html: str, base_url: str = ENTRY_URL) -> List[Dict[str, str]]:
    soup = make_soup(entry_html)
    sets: List[Dict[str, str]] = []
    seen_urls: Set[str] = set()

    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href or href.startswith("#") or href.startswith("javascript:"):
            continue
        full_url = urljoin(base_url, href)
        parsed = urlparse(full_url)
        qs = parse_qs(parsed.query)

        if "qa.php" in parsed.path and ("series" in qs or "按此查看收錄卡牌Q&A" in a.get_text(" ", strip=True)):
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)

            container = a.find_parent(["li", "article", "div", "section"])
            title = ""
            updated_at = ""
            if container:
                lines = [ln.strip() for ln in container.get_text("\n", strip=True).splitlines() if ln.strip()]
                for ln in lines:
                    if DATE_PATTERN.fullmatch(ln) and not updated_at:
                        updated_at = ln
                for ln in lines:
                    if re.search(r"【(?:OP|EB|PRB|ST|P)[-\s]?\d+】", ln, re.IGNORECASE):
                        title = ln
                        break
                if not title:
                    title = lines[0] if lines else ""
            if not title and "series" in qs:
                title = unquote(qs["series"][0])

            sets.append({"title": title or full_url, "url": full_url, "updated_at": updated_at})

    return sets


def block_lines(el: Any) -> List[str]:
    if not el:
        return []
    for br in el.find_all("br"):
        br.replace_with("\n")
    raw = el.get_text("\n", strip=False)
    lines: List[str] = []
    for ln in raw.splitlines():
        s = re.sub(r"[ \t\r\f\v]+", " ", ln).strip()
        if s:
            lines.append(s)
    return lines


def is_pure_q_or_a_marker(s: str) -> Optional[str]:
    t = s.strip().upper()
    if t in {"Q", "Ｑ", "Q:", "Q：", "問題"}:
        return "Q"
    if t in {"A", "Ａ", "A:", "A：", "回答", "解答"}:
        return "A"
    return None


def parse_qa_items_from_set_html(
    html: str, set_url: str, set_title: str = "", set_updated_at: str = ""
) -> List[Dict[str, Any]]:
    soup = make_soup(html)
    main_el = soup.select_one("main, #contents, .contents, .content, .qaArea, .qa-area, body") or soup

    for bad in main_el.select("script, style, nav, header, footer, select, form"):
        bad.decompose()

    lines = block_lines(main_el)
    items: List[Dict[str, Any]] = []
    seen_hashes: Set[str] = set()

    current_card_nos: List[str] = []
    current_qa_num: str = ""
    mode: Optional[str] = None
    q_buf: List[str] = []
    a_buf: List[str] = []

    def flush_item() -> None:
        nonlocal mode, q_buf, a_buf
        q_text = "\n".join(q_buf).strip()
        a_text = "\n".join(a_buf).strip()
        q_buf = []
        a_buf = []
        mode = None

        if not q_text or not a_text:
            return
        if len(q_text) <= 2 and q_text.isdigit():
            return
        if a_text == set_title or a_text.startswith("補充包 ") or a_text.startswith("起始牌組 "):
            return

        cards = list(current_card_nos)
        if not cards:
            for m in CARD_NO_PATTERN.finditer(q_text + "\n" + a_text):
                c = normalize_card_no(m.group(0))
                if c and c not in cards:
                    cards.append(c)

        qa_id = f"Q{current_qa_num}" if current_qa_num else ""
        raw_hash_src = f"{qa_id}|{q_text}|{a_text}"
        item_hash = hashlib.md5(raw_hash_src.encode("utf-8")).hexdigest()[:10]
        if item_hash in seen_hashes:
            return
        seen_hashes.add(item_hash)

        items.append(
            {
                "id": qa_id or f"QA-{item_hash[:6].upper()}",
                "hash": item_hash,
                "card_no": cards[0] if cards else "",
                "card_nos": cards,
                "base_card_nos": sorted({strip_variant_suffix(c) for c in cards if c}),
                "series": set_title,
                "updated_at": set_updated_at,
                "q": q_text,
                "a": a_text,
                "url": set_url,
            }
        )

    i = 0
    while i < len(lines):
        ln = lines[i]

        card_matches = [normalize_card_no(m.group(0)) for m in CARD_NO_PATTERN.finditer(ln)]
        if card_matches and len(ln) <= 60 and not re.match(r"^[QＱAＡ]\s*[:：]", ln, re.IGNORECASE):
            if q_buf and a_buf:
                flush_item()
            current_card_nos = []
            for c in card_matches:
                if c not in current_card_nos:
                    current_card_nos.append(c)
            i += 1
            continue

        if re.fullmatch(r"\d{4,6}", ln):
            if q_buf and a_buf:
                flush_item()
            current_qa_num = ln
            i += 1
            continue

        marker = is_pure_q_or_a_marker(ln)
        if marker == "Q":
            if q_buf and a_buf:
                flush_item()
            mode = "Q"
            if i + 1 < len(lines) and not is_pure_q_or_a_marker(lines[i + 1]):
                nxt = lines[i + 1]
                if not re.fullmatch(r"\d{4,6}", nxt) and not CARD_NO_PATTERN.search(nxt):
                    q_buf.append(nxt)
                    i += 2
                    continue
            i += 1
            continue

        if marker == "A":
            mode = "A"
            if i + 1 < len(lines) and not is_pure_q_or_a_marker(lines[i + 1]):
                nxt = lines[i + 1]
                if not re.fullmatch(r"\d{4,6}", nxt) and not CARD_NO_PATTERN.search(nxt):
                    a_buf.append(nxt)
                    i += 2
                    continue
            i += 1
            continue

        m_q = re.match(r"^[QＱ]\s*[:：]\s*(.+)$", ln)
        if m_q:
            if q_buf and a_buf:
                flush_item()
            mode = "Q"
            q_buf.append(m_q.group(1).strip())
            i += 1
            continue

        m_a = re.match(r"^[AＡ]\s*[:：]\s*(.+)$", ln)
        if m_a:
            mode = "A"
            a_buf.append(m_a.group(1).strip())
            i += 1
            continue

        if mode == "A":
            if re.match(r"^使用(?:這個|這張)", ln) and a_buf:
                flush_item()
                mode = "Q"
                q_buf.append(ln)
            else:
                a_buf.append(ln)
        elif mode == "Q":
            q_buf.append(ln)

        i += 1

    if q_buf and a_buf:
        flush_item()

    return items


def write_json_atomic(filepath: str, data: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    tmp_path = f"{filepath}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, filepath)


def main() -> int:
    parser = argparse.ArgumentParser(description="重新抓取並清理航海王卡牌判例 qa.json")
    parser.add_argument("--url", default="", help="直接指定單一判例頁網址")
    parser.add_argument("--out", default="qa.json", help="輸出 JSON 檔案（預設：qa.json）")
    parser.add_argument("--engine", choices=["auto", "requests", "playwright"], default="playwright")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--match", default="")
    parser.add_argument("--limit-sets", type=int, default=0)
    parser.add_argument("--delay", type=float, default=0.8)
    args = parser.parse_args()

    browser_ctx = None
    browser = None
    if args.engine in ("playwright", "auto"):
        try:
            browser_ctx = BrowserFetcher(headless=not args.headed)
            browser = browser_ctx.__enter__()
        except Exception as exc:
            if args.engine == "playwright":
                print(f"錯誤：Playwright 啟動失敗：{exc}", file=sys.stderr, flush=True)
                return 1
            print(f"警告：Playwright 無法啟動，改用 requests 模式：{exc}", file=sys.stderr, flush=True)
            browser_ctx = None
            browser = None

    try:
        targets: List[Dict[str, str]] = []
        if args.url.strip():
            parsed = urlparse(args.url.strip())
            qs = parse_qs(parsed.query)
            title = unquote(qs["series"][0]) if "series" in qs else args.url.strip()
            targets.append({"title": title, "url": args.url.strip(), "updated_at": ""})
        else:
            entry_html = get_page_html(ENTRY_URL, args.engine, browser)
            targets = extract_set_links(entry_html, ENTRY_URL)
            if args.match.strip():
                kw = args.match.strip().lower()
                targets = [s for s in targets if kw in s["title"].lower() or kw in s["url"].lower()]
            if args.limit_sets > 0:
                targets = targets[: args.limit_sets]

        if not targets:
            print("警告：未能從入口頁解析出任何系列連結。", file=sys.stderr, flush=True)

        dedup: Dict[str, Dict[str, Any]] = {}
        for idx, t in enumerate(targets, start=1):
            try:
                html = get_page_html(t["url"], args.engine, browser)
                parsed_items = parse_qa_items_from_set_html(
                    html, t["url"], set_title=t["title"], set_updated_at=t.get("updated_at", "")
                )
                for it in parsed_items:
                    dedup_key = f"{it['id']}|{it['hash']}"
                    if dedup_key not in dedup:
                        dedup[dedup_key] = it
                    else:
                        merged_nos = sorted(set(dedup[dedup_key]["card_nos"]) | set(it["card_nos"]))
                        dedup[dedup_key]["card_nos"] = merged_nos
                        dedup[dedup_key]["base_card_nos"] = sorted(
                            {strip_variant_suffix(c) for c in merged_nos if c}
                        )
                        if not dedup[dedup_key]["card_no"] and merged_nos:
                            dedup[dedup_key]["card_no"] = merged_nos[0]
                print(f"[{idx}/{len(targets)}] {t['title']} -> 有效判例 {len(parsed_items)} 筆", flush=True)
            except Exception as exc:
                print(f"  警告：抓取系列 {t['title']} 失敗：{exc}", file=sys.stderr, flush=True)

            if idx < len(targets) and args.delay > 0:
                time.sleep(args.delay)

        all_items = list(dedup.values())
        all_items.sort(key=lambda x: (x.get("card_no", ""), x.get("id", "")))

        if len(all_items) == 0:
            if os.path.exists(args.out) and os.path.getsize(args.out) > 100:
                print("警告：本次未解析出任何判例，保留既有 qa.json 避免覆蓋。", file=sys.stderr, flush=True)
                return 0
            print("錯誤：未解析出任何判例項目，中止寫入空檔。", file=sys.stderr, flush=True)
            return 1

        qa_payload = {
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "total": len(all_items),
            "items": all_items,
        }
        write_json_atomic(args.out, qa_payload)
        print(f"完成判例輸出：{args.out}（共 {qa_payload['total']} 筆）", flush=True)
        return 0
    finally:
        if browser_ctx:
            browser_ctx.__exit__(None, None, None)


if __name__ == "__main__":
    raise SystemExit(main())
