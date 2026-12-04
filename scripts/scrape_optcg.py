import argparse
import hashlib
import json
import os
import re
import sys
import time
from html import unescape
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://asia-tc.onepiece-cardgame.com"
CARDLIST_URL = f"{BASE_URL}/cardlist/"
QA_URL = f"{BASE_URL}/rules/qa.php"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": f"{BASE_URL}/cardlist/",
}


def create_session(timeout: int = 25, retries: int = 3) -> requests.Session:
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    session.request_timeout = timeout  # type: ignore[attr-defined]
    session.max_retries = retries  # type: ignore[attr-defined]
    return session


def fetch_html(session: requests.Session, url: str, params: Optional[Dict[str, Any]] = None) -> str:
    timeout = getattr(session, "request_timeout", 25)
    max_retries = getattr(session, "max_retries", 3)
    last_err: Optional[Exception] = None

    for attempt in range(1, max_retries + 1):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text
        except Exception as exc:
            last_err = exc
            if attempt < max_retries:
                time.sleep(1.2 * attempt)

    raise RuntimeError(f"抓取失敗 [{url}]：{last_err}")


def clean_text(raw: Optional[str]) -> str:
    if not raw:
        return ""
    text = unescape(str(raw))
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_card_no(raw_no: str) -> str:
    code = clean_text(raw_no).upper()
    code = re.sub(r"^(OP|EB|PRB|ST|P)[-_]?(\d+)[-_]?(\d+)", r"\1\2-\3", code)
    return code


def normalize_color(raw_color: str) -> str:
    txt = clean_text(raw_color)
    if not txt or txt == "-":
        return "-"
    parts = [p.strip() for p in re.split(r"[/／、,，\s]+", txt) if p.strip()]
    valid_colors = [p for p in parts if p in {"紅", "綠", "藍", "紫", "黑", "黃"}]
    if valid_colors:
        return "/".join(valid_colors)
    return "/".join(parts) if parts else "-"


def build_uid(card_no: str, image_url: str, series_id: str) -> str:
    norm_no = normalize_card_no(card_no)
    m = re.search(
        r"[_-]([pP]\d+|r\d+|alt|parallel)(?=\.[a-z]+(?:[?#].*)?$)",
        image_url or "",
        re.IGNORECASE,
    )
    if m:
        raw_suffix = m.group(1).lower()
        if raw_suffix.startswith("p"):
            suffix = f"p_{raw_suffix[1:]}" if len(raw_suffix) > 1 else "p"
        else:
            suffix = f"p_{raw_suffix}"
        return f"{norm_no}_{suffix}" if norm_no else f"CARD_{suffix}"
    if norm_no:
        return norm_no
    digest = hashlib.md5(f"{series_id}|{image_url}".encode("utf-8")).hexdigest()[:8]
    return f"CARD_{digest}"


def extract_series_list(soup: BeautifulSoup) -> List[Tuple[str, str]]:
    series_list: List[Tuple[str, str]] = []
    seen: Set[str] = set()

    for select in soup.find_all("select"):
        sel_id = (select.get("id") or "").lower()
        sel_name = (select.get("name") or "").lower()
        if "series" in sel_id or "series" in sel_name or "pack" in sel_id:
            for opt in select.find_all("option"):
                val = clean_text(opt.get("value"))
                label = clean_text(opt.get_text())
                if val and val not in seen:
                    seen.add(val)
                    series_list.append((val, label or val))

    if not series_list:
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "series=" in href:
                parsed = urlparse(urljoin(CARDLIST_URL, href))
                qs = parse_qs(parsed.query)
                vals = qs.get("series", [])
                if vals and vals[0] not in seen:
                    seen.add(vals[0])
                    series_list.append((vals[0], clean_text(a.get_text()) or vals[0]))

    return series_list


def parse_card_element(el: Any, series_id: str, series_title: str) -> Optional[Dict[str, Any]]:
    data_src = el.get("data-src") or ""
    img = el.find("img")
    img_src = ""
    if img:
        img_src = img.get("data-src") or img.get("src") or ""
    if not img_src and data_src:
        img_src = data_src

    if img_src and "noimage" not in img_src.lower() and "dummy" not in img_src.lower():
        image_url = urljoin(CARDLIST_URL, img_src)
    else:
        image_url = ""

    info_col = el.find(class_=re.compile(r"(info|card.?spec|detail|meta)", re.I)) or el
    texts = [clean_text(t) for t in info_col.stripped_strings if clean_text(t)]
    joined_text = "\n".join(texts)

    card_no_match = re.search(
        r"\b((?:OP|EB|PRB|ST|P)[-_]?\d{1,3}[-_]?\d{1,3})\b",
        joined_text,
        re.IGNORECASE,
    )
    if not card_no_match and image_url:
        card_no_match = re.search(
            r"\b((?:OP|EB|PRB|ST|P)\d{2,3}-\d{3})\b",
            image_url,
            re.IGNORECASE,
        )

    card_no = normalize_card_no(card_no_match.group(1)) if card_no_match else ""

    name_el = el.find(class_=re.compile(r"(cardName|name|title)", re.I))
    name = clean_text(name_el.get_text()) if name_el else ""
    if not name and texts:
        for t in texts:
            if t != card_no and len(t) >= 2 and not re.match(
                r"^(LEADER|CHARACTER|EVENT|STAGE|SR|R|UC|C|SEC|L|SP)$", t, re.I
            ):
                name = t
                break

    if not card_no and not name and not image_url:
        return None

    def pick_labeled_value(labels: List[str], fallback_regex: Optional[str] = None) -> str:
        for i, tok in enumerate(texts):
            for lbl in labels:
                if tok == lbl or tok.startswith(f"{lbl}：") or tok.startswith(f"{lbl}:"):
                    after = re.sub(rf"^{re.escape(lbl)}[：:\s]*", "", tok).strip()
                    if after:
                        return after
                    if i + 1 < len(texts):
                        return texts[i + 1]
        if fallback_regex:
            m = re.search(fallback_regex, joined_text, re.MULTILINE)
            if m:
                return clean_text(m.group(1))
        return "-"

    card_type = pick_labeled_value(["種類", "Type"], r"\b(LEADER|CHARACTER|EVENT|STAGE)\b")
    rarity = pick_labeled_value(["稀有度", "Rarity"], r"\b(SEC|SR|R|UC|C|L|SP)\b")
    raw_color = pick_labeled_value(
        ["顏色", "Color"],
        r"(?:紅|綠|藍|紫|黑|黃)(?:\s*[/／、,，]?\s*(?:紅|綠|藍|紫|黑|黃))*",
    )
    color = normalize_color(raw_color)
    cost_or_life = pick_labeled_value(["費用", "生命值", "Cost", "Life"], r"(?:費用|生命)[：:\s]*([0-9-]+)")
    power = pick_labeled_value(["力量值", "力量", "Power"], r"(?:力量)[：:\s]*([0-9-]+)")
    counter = pick_labeled_value(["反擊值", "反擊", "Counter"], r"(?:反擊)[：:\s]*([+0-9-]+)")
    attribute = pick_labeled_value(["屬性", "Attribute"])
    feature = pick_labeled_value(["特徵", "類型", "Feature"], r"(?:特徵)[：:\s]*([^\n]+)")
    block = pick_labeled_value(["擴張記號", "Block"], r"(?:擴張記號)[：:\s]*([0-9A-Za-z-]+)")
    get_info = pick_labeled_value(["獲取方法", "獲取方式", "入手方法", "Get Info"]) or series_title

    effect_el = el.find(class_=re.compile(r"(effect|text|ability)", re.I))
    effect = clean_text(effect_el.decode_contents() if effect_el else "")

    trigger_el = el.find(class_=re.compile(r"trigger", re.I))
    trigger = clean_text(trigger_el.decode_contents() if trigger_el else "-")
    if not trigger:
        m_trig = re.search(r"(【觸發】[\s\S]+)$", effect)
        if m_trig:
            trigger = m_trig.group(1).strip()

    uid = build_uid(card_no or name, image_url, series_id)

    return {
        "uid": uid,
        "card_no": card_no or uid,
        "name": name or uid,
        "series_id": series_id,
        "series_title": series_title,
        "type": card_type.upper() if card_type.upper() in {"LEADER", "CHARACTER", "EVENT", "STAGE"} else card_type,
        "rarity": rarity,
        "color": color,
        "cost_or_life": cost_or_life,
        "power": power,
        "counter": counter,
        "attribute": attribute,
        "feature": feature,
        "block": block,
        "get_info": get_info,
        "effect": effect or "-",
        "trigger": trigger or "-",
        "image_url": image_url,
    }


def parse_cards_from_html(html: str, series_id: str, series_title: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    candidates = soup.select(
        ".resultCol .modalCol, .cardList .cardItem, .card-list .card-item, "
        "[class*='cardCol'], [class*='cardBox'], [class*='card-box'], dl.modalCol"
    )
    if not candidates:
        candidates = [
            el for el in soup.find_all(["div", "li", "dl"])
            if el.find("img") and len(list(el.stripped_strings)) >= 3
        ]

    cards: List[Dict[str, Any]] = []
    seen_uids: Set[str] = set()

    for el in candidates:
        parsed = parse_card_element(el, series_id, series_title)
        if not parsed:
            continue
        if parsed["uid"] in seen_uids:
            continue
        seen_uids.add(parsed["uid"])
        cards.append(parsed)

    return cards


def scrape_all_cards(
    session: requests.Session, max_series: Optional[int] = None, delay: float = 0.35
) -> List[Dict[str, Any]]:
    root_html = fetch_html(session, CARDLIST_URL)
    root_soup = BeautifulSoup(root_html, "html.parser")
    series_list = extract_series_list(root_soup)

    if not series_list:
        series_list = [("", "全部卡表")]

    if max_series is not None and max_series > 0:
        series_list = series_list[:max_series]

    merged_by_uid: Dict[str, Dict[str, Any]] = {}
    root_cards = parse_cards_from_html(root_html, "", "全部卡表")
    for c in root_cards:
        merged_by_uid[c["uid"]] = c

    total_series = len(series_list)
    for idx, (s_id, s_title) in enumerate(series_list, start=1):
        if not s_id:
            continue
        print(f"[卡表] ({idx}/{total_series}) 抓取系列：{s_id} - {s_title}", flush=True)
        try:
            s_html = fetch_html(session, CARDLIST_URL, params={"series": s_id})
            s_cards = parse_cards_from_html(s_html, s_id, s_title)
            for c in s_cards:
                existing = merged_by_uid.get(c["uid"])
                if not existing:
                    merged_by_uid[c["uid"]] = c
                else:
                    if not existing.get("series_id"):
                        existing["series_id"] = c["series_id"]
                        existing["series_title"] = c["series_title"]
                    if not existing.get("image_url") and c.get("image_url"):
                        existing["image_url"] = c["image_url"]
        except Exception as exc:
            print(f"  警告：系列 {s_id} 抓取失敗：{exc}", file=sys.stderr, flush=True)

        time.sleep(delay)

    result = list(merged_by_uid.values())
    result.sort(key=lambda x: (x.get("card_no", ""), x.get("uid", "")))
    return result


def extract_qa_series_options(soup: BeautifulSoup) -> List[str]:
    options: List[str] = []
    seen: Set[str] = set()
    for select in soup.find_all("select"):
        sel_name = (select.get("name") or "").lower()
        sel_id = (select.get("id") or "").lower()
        if "series" in sel_name or "series" in sel_id:
            for opt in select.find_all("option"):
                val = clean_text(opt.get("value"))
                if val and val not in seen:
                    seen.add(val)
                    options.append(val)
    return options


def parse_qa_items_from_html(html: str, page_url: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: List[Dict[str, Any]] = []

    blocks = soup.select(
        ".qaList .qaItem, .qa-list .qa-item, [class*='qaBox'], [class*='qa-box'], dl.qaList, .faqItem"
    )
    if not blocks:
        blocks = [
            div for div in soup.find_all(["div", "li", "dl"])
            if re.search(r"\bQ\d*\b|Q[：:]", div.get_text(" ", strip=True))
            and ("A:" in div.get_text(" ", strip=True) or "A：" in div.get_text(" ", strip=True))
            and len(list(div.find_all(["div", "li", "dl"]))) <= 3
        ]

    for blk in blocks:
        raw_text = clean_text(blk.decode_contents())
        if not raw_text:
            continue

        q_match = re.search(r"(?:^|\n)\s*Q\s*[：:\n]\s*([\s\S]+?)(?=(?:\n\s*A\s*[：:\n])|$)", raw_text)
        a_match = re.search(r"(?:^|\n)\s*A\s*[：:\n]\s*([\s\S]+?)(?=(?:\n\s*Q\d*\b)|$)", raw_text)

        q_text = clean_text(q_match.group(1)) if q_match else ""
        a_text = clean_text(a_match.group(1)) if a_match else ""
        if not q_text and not a_text:
            continue

        id_match = re.search(r"\b(Q\d+)\b", raw_text)
        qa_id = id_match.group(1) if id_match else ""

        date_match = re.search(r"\b(20\d{2}[./-]\d{1,2}[./-]\d{1,2})\b", raw_text)
        updated_at = date_match.group(1) if date_match else ""

        card_nos = sorted({
            normalize_card_no(m)
            for m in re.findall(
                r"\b(?:OP|EB|PRB|ST|P)[-_]?\d{1,3}[-_]?\d{1,3}(?:_[pP]\d+)?\b",
                f"{q_text} {a_text} {raw_text}",
                re.IGNORECASE,
            )
        })

        link_el = blk.find("a", href=True)
        item_url = urljoin(page_url, link_el["href"]) if link_el else page_url

        digest = hashlib.md5(f"{qa_id}|{q_text}|{a_text}".encode("utf-8")).hexdigest()[:10]
        items.append({
            "id": qa_id,
            "hash": digest,
            "card_nos": card_nos,
            "card_no": card_nos[0] if card_nos else "",
            "q": q_text,
            "a": a_text,
            "updated_at": updated_at,
            "url": item_url,
        })

    return items


def scrape_all_qa(
    session: requests.Session, max_series: Optional[int] = None, delay: float = 0.35
) -> Dict[str, Any]:
    base_params = {"tab": "cardqa", "type": "1"}
    first_html = fetch_html(session, QA_URL, params=base_params)
    soup = BeautifulSoup(first_html, "html.parser")
    series_opts = extract_qa_series_options(soup)

    if max_series is not None and max_series > 0:
        series_opts = series_opts[:max_series]

    dedup: Dict[str, Dict[str, Any]] = {}

    def ingest(html_str: str, req_params: Dict[str, Any]) -> None:
        qs = "&".join(f"{k}={unquote(str(v))}" for k, v in req_params.items())
        full_url = f"{QA_URL}?{qs}"
        for it in parse_qa_items_from_html(html_str, full_url):
            key = f"{it.get('id')}|{it.get('hash')}"
            if key not in dedup:
                dedup[key] = it
            else:
                existing_nos = set(dedup[key].get("card_nos") or [])
                existing_nos.update(it.get("card_nos") or [])
                dedup[key]["card_nos"] = sorted(existing_nos)
                if not dedup[key].get("card_no") and dedup[key]["card_nos"]:
                    dedup[key]["card_no"] = dedup[key]["card_nos"][0]

    ingest(first_html, base_params)

    total = len(series_opts)
    for idx, s_val in enumerate(series_opts, start=1):
        print(f"[判例 QA] ({idx}/{total}) 抓取系列：{s_val}", flush=True)
        try:
            q_params = {"tab": "cardqa", "type": "1", "series": s_val}
            html_page = fetch_html(session, QA_URL, params=q_params)
            ingest(html_page, q_params)
        except Exception as exc:
            print(f"  警告：判例系列 {s_val} 抓取失敗：{exc}", file=sys.stderr, flush=True)
        time.sleep(delay)

    items = list(dedup.values())
    items.sort(key=lambda x: (x.get("card_no", ""), x.get("id", "")))
    return {
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total": len(items),
        "items": items,
    }


def write_json_atomic(filepath: str, data: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    tmp_path = f"{filepath}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, filepath)


def main() -> int:
    parser = argparse.ArgumentParser(description="OPTCG 官方卡表與判例爬蟲")
    parser.add_argument("--cards-out", default="all_cards.json", help="卡表 JSON 輸出路徑")
    parser.add_argument("--qa-out", default="qa.json", help="判例 JSON 輸出路徑")
    parser.add_argument("--only", choices=["all", "cards", "qa"], default="all", help="只抓卡表、只抓判例或全部")
    parser.add_argument("--max-series", type=int, default=0, help="限制最多抓取幾個系列（0 表示全部）")
    parser.add_argument("--delay", type=float, default=0.35, help="每次請求間隔秒數")
    args = parser.parse_args()

    max_s = args.max_series if args.max_series > 0 else None
    session = create_session()

    if args.only in ("all", "cards"):
        cards = scrape_all_cards(session, max_series=max_s, delay=args.delay)
        if not cards:
            print("錯誤：未解析出任何卡片資料，保留既有卡表避免覆蓋空資料。", file=sys.stderr)
            if not os.path.exists(args.cards_out):
                return 1
        else:
            write_json_atomic(args.cards_out, cards)
            print(f"完成卡表輸出：{args.cards_out}（共 {len(cards)} 張）", flush=True)

    if args.only in ("all", "qa"):
        qa_payload = scrape_all_qa(session, max_series=max_s, delay=args.delay)
        if qa_payload["total"] == 0 and os.path.exists(args.qa_out):
            print("警告：本次未解析出判例項目，保留既有 qa.json。", file=sys.stderr)
        else:
            write_json_atomic(args.qa_out, qa_payload)
            print(f"完成判例輸出：{args.qa_out}（共 {qa_payload['total']} 筆）", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
