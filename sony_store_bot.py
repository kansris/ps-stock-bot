#!/usr/bin/env python3
"""
Sony Store TH watcher: เฝ้าหลาย collection ผ่าน products.json (Shopify) แล้วแจ้งเตือน Discord

collection ที่เฝ้า (แก้ได้ที่ COLLECTIONS ด้านล่าง):
  - console      ตอนนี้ว่าง ({"products":[]}) -> แจ้งทันทีที่มีสินค้าโผล่ขึ้นมา
                 หลังจากนั้นแจ้งเมื่อมีสินค้าใหม่ หรือตัวเลือกเปลี่ยนจากหมด -> มีของ

ไม่แจ้งซ้ำทุกรอบตราบที่ข้อมูลไม่เปลี่ยน (กันสแปมทุก 5 นาที)

ความทนทาน: ดึงข้อมูลพลาด (timeout / 429 / 5xx) จะลองใหม่อัตโนมัติ และถ้ายังพลาดก็ข้ามรอบนั้นเงียบๆ
(exit 0) รอบถัดไปค่อยลองใหม่ ถ้าพลาดติดกัน FAIL_ALERT_AFTER รอบ จะแจ้ง Discord 1 ครั้งและให้ job ขึ้นแดง

รัน:            python3 sony_store_bot.py
ทดสอบแจ้งเตือน:  python3 sony_store_bot.py --test-notify
ตัวแปร: DISCORD_WEBHOOK (และ TELEGRAM_TOKEN / TELEGRAM_CHAT_ID ถ้าใช้)
"""
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

SITE = "https://store.sony.co.th"
STATE_FILE = Path(__file__).with_name("sony_state.json")
PAGE_SIZE = 250
CHUNK_LIMIT = 1800  # Discord จำกัด 2000 ตัวอักษร/ข้อความ
TIMEOUT = (8, 15)  # (connect, read) วินาที
FAIL_ALERT_AFTER = 12  # พลาดติดกันกี่รอบถึงแจ้งเตือน (12 รอบ x 5 นาที = ราว 1 ชั่วโมง)

COLLECTIONS = [
    # alert_initial=True : รอบแรกที่เจอสินค้า แจ้งทันที (ใช้กับ collection ที่ตอนนี้ว่าง)
    # alert_initial=False: รอบแรกแค่บันทึกสถานะตั้งต้น (ใช้กับ collection ที่มีสินค้าอยู่แล้ว)
    {"name": "console", "handle": "console", "alert_initial": True},
    # อยากเฝ้า collection อื่นเพิ่ม ให้เติมบรรทัดแบบนี้ (alert_initial=False เหมาะกับ collection ที่มีสินค้าอยู่แล้ว):
    # {"name": "accessories", "handle": "gamesaccessories-1", "alert_initial": False},
]

HEADERS = {
    "accept": "application/json,*/*",
    "accept-language": "th,en-US;q=0.9,en;q=0.8",
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
    ),
}


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    retry = Retry(
        total=2,
        backoff_factor=3,  # รอ 0s, 6s ระหว่างการลองใหม่
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
        respect_retry_after_header=False,
        raise_on_status=False,  # ลองครบแล้วให้คืน response สุดท้าย เพื่อให้โค้ดข้างล่างจัดการเอง
    )
    s.mount("https://", HTTPAdapter(max_retries=retry))
    return s


SESSION = make_session()


def fetch_products(handle: str) -> list:
    url = f"{SITE}/collections/{handle}/products.json"
    products = []
    page = 1
    while True:
        r = SESSION.get(url, params={"limit": PAGE_SIZE, "page": page}, timeout=TIMEOUT)
        if r.status_code in (403, 429):
            raise RuntimeError(f"HTTP {r.status_code}: ถูกบล็อก/จำกัดความถี่")
        r.raise_for_status()
        try:
            batch = r.json().get("products", [])
        except ValueError:
            raise RuntimeError("ตอบกลับไม่ใช่ JSON (อาจเป็นหน้าบล็อก bot): " + r.text[:200])
        products.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
        page += 1
        time.sleep(1)
    return products


def snapshot(products: list) -> dict:
    snap = {}
    for p in products:
        variants = p.get("variants") or []
        prices = []
        for v in variants:
            try:
                prices.append(float(v.get("price")))
            except (TypeError, ValueError):
                pass
        snap[str(p["id"])] = {
            "title": p.get("title", "(ไม่มีชื่อ)"),
            # handle บางอันมีอักขระพิเศษ (เช่น ® ™) จึงต้อง percent-encode
            "url": f"{SITE}/products/{quote(p.get('handle', ''), safe='')}",
            "price": min(prices) if prices else None,
            "variants": {str(v["id"]): bool(v.get("available")) for v in variants},
        }
    return snap


def diff(prev: dict, cur: dict):
    new, restocked = [], []
    for pid, p in cur.items():
        old = prev.get(pid)
        if old is None:
            new.append(p)
        elif any(avail and not old["variants"].get(vid, False) for vid, avail in p["variants"].items()):
            restocked.append(p)
    return new, restocked


def fmt(p: dict, tag: str) -> str:
    in_stock = any(p["variants"].values())
    status = "มีของ" if in_stock else "ยังไม่มีของ/หมด"
    line = f"{tag} {p['title']} [{status}]"
    if p["price"] is not None:
        line += f"\nราคา ฿{p['price']:,.0f}"
    return line + f"\n{p['url']}"


def notify(text: str) -> bool:
    """ส่งแจ้งเตือน คืน True ถ้าไม่มีช่องทางใดล้มเหลว"""
    print(text)
    ok = True
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat, "text": text[:4000]},
                timeout=15,
            )
            r.raise_for_status()
        except Exception as e:
            print(f"[telegram error] {e}", file=sys.stderr)
            ok = False
    hook = os.getenv("DISCORD_WEBHOOK")
    if hook:
        try:
            r = requests.post(hook, json={"content": text[:1900]}, timeout=15)
            r.raise_for_status()
        except Exception as e:
            print(f"[discord error] {e}", file=sys.stderr)
            ok = False
    return ok


def notify_changes(c: dict, new: list, restocked: list) -> bool:
    """ส่งรายการเปลี่ยนแปลง แบ่งเป็นหลายข้อความถ้ายาวเกิน"""
    header = (
        f"🎮 Sony Store ({c['name']}) มีความเคลื่อนไหว!\n"
        f"ดูทั้งหมด: {SITE}/th/collections/{c['handle']}"
    )
    blocks = [fmt(p, "🆕") for p in new] + [fmt(p, "🟢 กลับมามีของ:") for p in restocked]
    ok = True
    chunk = header
    for b in blocks:
        if len(chunk) + len(b) + 2 > CHUNK_LIMIT:
            ok &= notify(chunk)
            chunk = header + " (ต่อ)"
        chunk += "\n\n" + b
    ok &= notify(chunk)
    return ok


def load_state():
    """คืน (collections, failures)"""
    if not STATE_FILE.exists():
        return {}, {}
    raw = json.loads(STATE_FILE.read_text())
    if "collections" in raw:
        return raw["collections"], raw.get("failures", {})
    return {"console": raw}, {}  # รูปแบบเก่า (ตอนที่มีแค่ console)


def save_state(state: dict, failures: dict) -> None:
    STATE_FILE.write_text(
        json.dumps({"collections": state, "failures": failures}, ensure_ascii=False, indent=2)
    )


def run_once() -> None:
    state, failures = load_state()
    notify_problems = []
    alerts = []

    for c in COLLECTIONS:
        name = c["name"]
        try:
            snap = snapshot(fetch_products(c["handle"]))
        except Exception as e:
            failures[name] = failures.get(name, 0) + 1
            print(f"[{name}] ดึงข้อมูลไม่สำเร็จ ({failures[name]} รอบติดกัน): {e}", file=sys.stderr)
            if failures[name] == FAIL_ALERT_AFTER:
                alerts.append(
                    f"⚠️ Sony Store ({name}) ดึงข้อมูลไม่สำเร็จติดกัน {FAIL_ALERT_AFTER} รอบ\n"
                    f"ล่าสุด: {str(e)[:300]}"
                )
            continue
        failures[name] = 0
        print(f"[{time.strftime('%H:%M:%S')}] {name}: {len(snap)} รายการ")

        first_run = name not in state
        if first_run and not c["alert_initial"]:
            print(f"[{name}] รอบแรก: บันทึกสถานะตั้งต้นไว้ (ยังไม่แจ้งเตือน)")
            state[name] = snap
            continue

        new, restocked = diff(state.get(name, {}), snap)
        if new or restocked:
            if not notify_changes(c, new, restocked):
                print(f"[{name}] แจ้งเตือนไม่สำเร็จ จะลองใหม่รอบหน้า", file=sys.stderr)
                notify_problems.append(name)
                continue  # ไม่บันทึกสถานะของ collection นี้ เพื่อให้รอบหน้าแจ้งซ้ำ
        elif not snap:
            print(f"[{name}] ยังว่างอยู่")
        state[name] = snap

    save_state(state, failures)
    for a in alerts:
        notify(a)
    # ข้ามรอบที่พลาดชั่วคราวเงียบๆ แต่ขึ้นแดงเมื่อแจ้งเตือนไม่ได้ หรือพลาดติดกันถึงเกณฑ์
    if notify_problems or any(n >= FAIL_ALERT_AFTER for n in failures.values()):
        sys.exit(1)


if __name__ == "__main__":
    if "--test-notify" in sys.argv:
        notify("✅ ทดสอบแจ้งเตือนจาก Sony Store bot")
    else:
        run_once()
