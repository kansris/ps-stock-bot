#!/usr/bin/env python3
"""
Sony Store TH watcher: เฝ้า https://store.sony.co.th/collections/console/products.json
ตอนนี้ collection นี้ว่าง ({"products":[]}) -> เมื่อมีสินค้าโผล่ขึ้นมา แจ้งเตือนเข้า Discord

แจ้งเตือนเมื่อ:
  - มีสินค้า "ใหม่" ที่ยังไม่เคยเห็น (รอบแรกที่ลิสต์ไม่ว่าง จะแจ้งทันที)
  - สินค้าที่เคยเห็นแล้ว มีตัวเลือกที่เปลี่ยนจากหมด -> มีของ
ไม่แจ้งซ้ำทุกรอบตราบที่ลิสต์เดิมไม่เปลี่ยน (กันสแปมทุก 5 นาที)

รัน:           python3 sony_store_bot.py
ทดสอบแจ้งเตือน: python3 sony_store_bot.py --test-notify
ตัวแปร: DISCORD_WEBHOOK (และ TELEGRAM_TOKEN / TELEGRAM_CHAT_ID ถ้าใช้)
"""
import json
import os
import sys
import time
from pathlib import Path

import requests

SITE = "https://store.sony.co.th"
COLLECTION_URL = SITE + "/collections/console/products.json"
STATE_FILE = Path(__file__).with_name("sony_state.json")
PAGE_SIZE = 250

HEADERS = {
    "accept": "application/json,*/*",
    "accept-language": "th,en-US;q=0.9,en;q=0.8",
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
    ),
}


def fetch_products() -> list:
    products = []
    page = 1
    while True:
        r = requests.get(
            COLLECTION_URL,
            params={"limit": PAGE_SIZE, "page": page},
            headers=HEADERS,
            timeout=30,
        )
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
            "url": f"{SITE}/products/{p.get('handle', '')}",
            "price": min(prices) if prices else None,
            "variants": {str(v["id"]): bool(v.get("available")) for v in variants},
        }
    return snap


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


def run_once() -> None:
    snap = snapshot(fetch_products())
    prev = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    print(f"[{time.strftime('%H:%M:%S')}] Sony console collection: {len(snap)} รายการ")

    new, restocked = [], []
    for pid, cur in snap.items():
        old = prev.get(pid)
        if old is None:
            new.append(cur)
        elif any(avail and not old["variants"].get(vid, False) for vid, avail in cur["variants"].items()):
            restocked.append(cur)

    if new or restocked:
        parts = [fmt(p, "🆕") for p in new] + [fmt(p, "🟢 กลับมามีของ:") for p in restocked]
        msg = "🎮 Sony Store (console) มีความเคลื่อนไหว!\n\n" + "\n\n".join(parts)
        if not notify(msg):
            print("แจ้งเตือนไม่สำเร็จ จะลองใหม่รอบหน้า", file=sys.stderr)
            return  # ไม่บันทึกสถานะ เพื่อให้รอบหน้าแจ้งซ้ำ
    elif not snap:
        print("ยังว่างอยู่ ({\"products\":[]})")

    STATE_FILE.write_text(json.dumps(snap, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if "--test-notify" in sys.argv:
        notify("✅ ทดสอบแจ้งเตือนจาก Sony Store bot")
    else:
        run_once()
