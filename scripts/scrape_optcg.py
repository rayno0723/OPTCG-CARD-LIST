import argparse
import json
import os
import random
import re
import time
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

BASE_URL = "https://asia-tc.onepiece-cardgame.com/cardlist/"
DEFAULT_OUTPUT_PATH = "all_cards.json"
DEFAULT_MIN_CARDS_THRESHOLD = 1000

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": BASE_URL,
    "Cache-Control": "no-cache",
}

ICON_MAP = {
    "type01": "打",
    "type02": "斬",
    "type03": "特",
    "type04": "射",
    "type05": "知",
}


def random_sleep(min_ms: int = 800, max_ms: int = 1600) -> None:
    """隨機延遲（預設 800 ~ 1600 毫秒），模擬真人操作節奏。"""
    delay_sec = random.randint(min_ms, max_ms) / 1000.0
    time.sleep(delay_sec)


def strip_html_tags(raw: str) -> str:
    """清除官網殘留的空白與換行，對應 JS 版 stripHtmlTags。"""
    if not raw:
        return ""
    return re.sub(r"\s+", " ", str(raw)).strip()


def clean_field_text(dl: Tag, selector: str) -> str:
    """移除欄位內的 h3 標題後回傳純文字，對應 JS 版 cleanText($, dl, selector)。"""
    el = dl.select_one(selector)
    if not el:
        return ""
    clone = BeautifulSoup(str(el), "html.parser")
    for h3 in clone.find_all("h3"):
        h3.decompose()
    for br in clone.find_all("br"):
        br.replace_with(" ")
    return strip_html_tags(clone.get_text(" "))


def parse_attribute(dl: Tag) -> str:
    """解析官網 .attribute 區塊的屬性文字（相容文字節點、img alt 與檔名反推）。"""
    attr_el = dl.select_one(".attribute")
    if not attr_el:
        return "-"

    clone = BeautifulSoup(str(attr_el), "html.parser")
    for h3 in clone.find_all("h3"):
        h3.decompose()

    # 1. 優先讀取純文字
    direct_text = re.sub(r"\s+", "", clone.get_text()).strip()
    if direct_text and direct_text != "-":
        return direct_text

    # 2. 若文字藏在 <img> 的 alt 屬性中
    img = clone.find("img")
    if isinstance(img, Tag):
        alt_text = (img.get("alt") or "").strip()
        if alt_text:
            return alt_text

        # 3. 保底方案：從圖檔檔名反推
        src = (img.get("src") or "").strip()
        for key, label in ICON_MAP.items():
            if key in src:
                return label

    return "-"


def fetch_all_series_list(session: requests.Session, timeout: int = 20) -> list[dict[str, str]]:
    """讀取官網卡表首頁下拉選單，擷取所有純數字系列 ID 與名稱。"""
    resp = session.get(BASE_URL, headers=HEADERS, timeout=timeout)
    if not resp.ok:
        raise RuntimeError(f"無法讀取首頁（可能遭阻擋或網站維護中），HTTP 狀態碼: {resp.status_code}")

    resp.encoding = resp.apparent_encoding or "utf-8"
    soup = BeautifulSoup(resp.text, "html.parser")
    series_list: list[dict[str, str]] = []

    for opt in soup.select("select#series option"):
        series_id = (opt.get("value") or "").strip()
        title = strip_html_tags(opt.get_text(" "))
        if series_id and re.fullmatch(r"\d+", series_id):
            series_list.append({"id": series_id, "title": title})

    return series_list


def scrape_single_series(
    session: requests.Session,
    series: dict[str, str],
    timeout: int = 20,
    save_html_dir: str | None = None,
) -> list[dict[str, Any]]:
    """抓取單一系列卡表並解析所有 dl.modalCol，輸出結構與 scrape_all.js 完全一致。"""
    target_url = f"{BASE_URL}?series={series['id']}"
    print(f"正在抓取 [{series['id']}] {series['title']}")

    resp = session.get(target_url, headers={**HEADERS, "Referer": BASE_URL}, timeout=timeout)
    if not resp.ok:
        print(f"⚠ 系列 [{series['id']}] 讀取失敗 (HTTP {resp.status_code})，跳過此系列")
        return []

    resp.encoding = resp.apparent_encoding or "utf-8"

    if save_html_dir:
        os.makedirs(save_html_dir, exist_ok=True)
        html_path = os.path.join(save_html_dir, f"series_{series['id']}.html")
        with open(html_path, "w", encoding="utf-8") as hf:
            hf.write(resp.text)

    soup = BeautifulSoup(resp.text, "html.parser")
    card_modals = soup.select("dl.modalCol")
    series_cards: list[dict[str, Any]] = []

    for idx, dl in enumerate(card_modals):
        if not isinstance(dl, Tag):
            continue

        card_uid = (dl.get("id") or "").strip() or f"{series['id']}_unknown_{idx + 1}"
        info_spans = [s.get_text(strip=True) for s in dl.select(".infoCol span")]
        card_no = info_spans[0] if len(info_spans) > 0 else ""
        rarity = info_spans[1] if len(info_spans) > 1 else ""
        card_type = info_spans[2] if len(info_spans) > 2 else ""

        img_tag = dl.select_one(".frontCol img")
        raw_img_src = ""
        if isinstance(img_tag, Tag):
            raw_img_src = (img_tag.get("data-src") or img_tag.get("src") or "").strip()
        full_img_url = urljoin(BASE_URL, raw_img_src) if raw_img_src else ""

        series_cards.append(
            {
                "series_id": series["id"],
                "series_title": series["title"],
                "uid": card_uid,
                "card_no": card_no,
                "name": clean_field_text(dl, ".cardName"),
                "rarity": rarity,
                "type": card_type,
                "color": clean_field_text(dl, ".color"),
                "cost_or_life": clean_field_text(dl, ".cost"),
                "attribute": parse_attribute(dl),
                "power": clean_field_text(dl, ".power"),
                "counter": clean_field_text(dl, ".counter"),
                "block": clean_field_text(dl, ".block"),
                "feature": clean_field_text(dl, ".feature"),
                "effect": clean_field_text(dl, ".text"),
                "trigger": clean_field_text(dl, ".trigger"),
                "get_info": clean_field_text(dl, ".getInfo"),
                "image_url": full_img_url,
                "local_image": "",
            }
        )

    return series_cards


def main() -> None:
    parser = argparse.ArgumentParser(description="航海王官方卡表爬蟲（1:1 對齊 scrape_all.js 結構與欄位）")
    parser.add_argument("--series", default=None, help="只抓指定系列代碼（例如：554118），方便本機快速測試")
    parser.add_argument("--list-series", action="store_true", help="僅列出偵測到的所有系列 ID 與名稱")
    parser.add_argument("--output", "-o", default=DEFAULT_OUTPUT_PATH, help="輸出 JSON 路徑（預設：all_cards.json）")
    parser.add_argument(
        "--min-cards",
        type=int,
        default=DEFAULT_MIN_CARDS_THRESHOLD,
        help="防空資料覆蓋安全門檻（預設：1000；指定 --series 測試時會自動忽略）",
    )
    parser.add_argument("--min-delay", type=int, default=800, help="系列請求最小延遲毫秒（預設：800）")
    parser.add_argument("--max-delay", type=int, default=1600, help="系列請求最大延遲毫秒（預設：1600）")
    parser.add_argument("--save-html-dir", default=None, help="儲存各系列原始 HTML 方便本機除錯")
    parser.add_argument("--timeout", type=int, default=20, help="HTTP 連線逾時秒數（預設：20）")

    args = parser.parse_args()

    with requests.Session() as session:
        all_series_list = fetch_all_series_list(session, timeout=args.timeout)
        print(f"偵測到 {len(all_series_list)} 個系列")

        if not all_series_list:
            raise RuntimeError("未偵測到任何卡包系列，可能遭遇防爬蟲驗證頁面，中止寫入以保護現有資料！")

        if args.list_series:
            for s in all_series_list:
                print(f"[{s['id']}] {s['title']}")
            return

        if args.series:
            target_series = [s for s in all_series_list if s["id"] == args.series]
            if not target_series:
                target_series = [{"id": args.series, "title": f"Series {args.series}"}]
        else:
            target_series = all_series_list

        all_cards_map: dict[str, dict[str, Any]] = {}
        for idx, series in enumerate(target_series):
            cards = scrape_single_series(
                session,
                series,
                timeout=args.timeout,
                save_html_dir=args.save_html_dir,
            )
            for card in cards:
                if card["uid"] not in all_cards_map:
                    all_cards_map[card["uid"]] = card

            if idx < len(target_series) - 1:
                random_sleep(args.min_delay, args.max_delay)

        unique_cards = list(all_cards_map.values())

        # 全系列抓取時執行防空資料覆蓋保護檢查
        if not args.series and len(unique_cards) < args.min_cards:
            raise RuntimeError(
                f"安全保護觸發：本次僅抓取到 {len(unique_cards)} 張卡片（低於安全門檻 {args.min_cards} 張），"
                f"已取消寫入，保留原有 {args.output}！"
            )

        out_dir = os.path.dirname(args.output)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)

        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(unique_cards, f, ensure_ascii=False, separators=(",", ":"))

        print(f"完成！通過安全檢查，共寫入 {len(unique_cards)} 張卡片至 {args.output}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        print(f"❌ 爬蟲執行中止：{err}")
        raise SystemExit(1)
