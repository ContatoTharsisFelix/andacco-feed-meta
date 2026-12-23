#!/usr/bin/env python3
"""Gera imagens com moldura e consolida o Feed Complementar XML para a Meta."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image, ImageOps

NS_G = "http://base.google.com/ns/1.0"
NS = {"g": NS_G}

ROOT_DIR = Path(__file__).resolve().parent
ASSETS_DIR = ROOT_DIR / "assets"
DOCS_DIR = ROOT_DIR / "docs"
IMGS_DIR = DOCS_DIR / "imgs"
MANIFEST_PATH = DOCS_DIR / "manifest.json"
FEED_OUT_PATH = DOCS_DIR / "feed_complementar.xml"
MERCHANT_FEED_OUT_PATH = DOCS_DIR / "feed_merchant_grade.xml"
INDEX_OUT_PATH = DOCS_DIR / "index.html"
MOLDURA_LOCAL_PATH = ASSETS_DIR / "MolduraBaseAndacco.png"

CANVAS_SIZE = 1080
# 1080 = Modo 1 (foto inteira 1080x1080 atras da moldura)
# 978  = Modo 3 (foto 978x978 centralizada total)
FIT_SIZE = int(os.getenv("FIT_SIZE") or "1080")
JPEG_QUALITY = int(os.getenv("JPEG_QUALITY") or "90")
MAX_WORKERS = int(os.getenv("MAX_WORKERS") or "8")
USER_AGENTS = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
)


def fetch_bytes(url: str, retries: int = 4, timeout: int = 30) -> bytes:
    """Baixa bytes com rotacao de User-Agent/headers para evitar bloqueios 403 pontuais."""
    last_err: Exception | None = None
    safe_url = url.split("?", 1)[0]
    for attempt in range(1, retries + 1):
        ua = USER_AGENTS[(attempt - 1) % len(USER_AGENTS)]
        headers = {
            "User-Agent": ua,
            "Accept": "application/xml,text/xml,image/*,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
            "Cache-Control": "no-cache",
        }
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as err:  # noqa: BLE001
            last_err = err
            if attempt < retries:
                time.sleep(2.0 * attempt)
    raise RuntimeError(f"Falha ao baixar {safe_url}: {last_err}")


def sha256_short(data: bytes, length: int = 8) -> str:
    return hashlib.sha256(data).hexdigest()[:length]


def safe_filename(product_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", product_id)


def load_moldura() -> tuple[Image.Image, str]:
    moldura_url = os.getenv("MOLDURA_URL", "").strip()
    if MOLDURA_LOCAL_PATH.exists():
        raw = MOLDURA_LOCAL_PATH.read_bytes()
    elif moldura_url:
        raw = fetch_bytes(moldura_url)
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        MOLDURA_LOCAL_PATH.write_bytes(raw)
    else:
        raise FileNotFoundError(
            f"Moldura nao encontrada em {MOLDURA_LOCAL_PATH} e MOLDURA_URL nao definida."
        )

    img = Image.open(BytesIO(raw)).convert("RGBA")
    if img.size != (CANVAS_SIZE, CANVAS_SIZE):
        img = img.resize((CANVAS_SIZE, CANVAS_SIZE), Image.Resampling.LANCZOS)

    config_sig = sha256_short(raw + f"|fit={FIT_SIZE}|q={JPEG_QUALITY}".encode("utf-8"))
    return img, config_sig


def parse_tray_xml(xml_bytes: bytes) -> list[dict[str, str]]:
    root = ET.fromstring(xml_bytes)
    items: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for item in root.findall("./channel/item"):
        pid = (item.findtext("g:id", default="", namespaces=NS) or "").strip()
        img_url = (item.findtext("g:image_link", default="", namespaces=NS) or "").strip()
        if not pid or pid in seen_ids:
            continue
        seen_ids.add(pid)
        items.append({"id": pid, "image_link": img_url})
    return items


def parse_grade_xml(xml_bytes: bytes) -> dict[str, str]:
    root = ET.fromstring(xml_bytes)
    grades: dict[str, str] = {}
    for item in root.findall("./channel/item"):
        pid = (item.findtext("g:id", default="", namespaces=NS) or "").strip()
        label = (item.findtext("g:custom_label_1", default="", namespaces=NS) or "").strip()
        if pid and label:
            grades[pid] = label
    return grades


def parse_merchant_variants(xml_bytes: bytes) -> list[dict[str, str]]:
    """Extrai variantes (<g:id> e <g:item_group_id>) do XML principal do Merchant."""
    root = ET.fromstring(xml_bytes)
    variants: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for item in root.findall("./channel/item"):
        vid = (item.findtext("g:id", default="", namespaces=NS) or "").strip()
        gid = (item.findtext("g:item_group_id", default="", namespaces=NS) or "").strip()
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)
        variants.append({"id": vid, "parent_id": gid or vid.split("-")[0]})
    return variants


def detect_corner_color(img: Image.Image) -> tuple[int, int, int, int]:
    rgb = img.convert("RGB")
    w, h = rgb.size
    px = rgb.getpixel((min(5, w - 1), min(5, h - 1)))
    return (px[0], px[1], px[2], 255)


def render_composite(prod_bytes: bytes, moldura: Image.Image) -> bytes:
    prod = Image.open(BytesIO(prod_bytes))
    prod = ImageOps.exif_transpose(prod).convert("RGBA")

    corner = detect_corner_color(prod)
    if prod.size == (FIT_SIZE, FIT_SIZE):
        fitted = prod
    else:
        fitted = ImageOps.pad(
            prod,
            (FIT_SIZE, FIT_SIZE),
            method=Image.Resampling.LANCZOS,
            color=corner,
        )

    if FIT_SIZE == CANVAS_SIZE:
        canvas = fitted
    else:
        canvas = Image.new("RGBA", (CANVAS_SIZE, CANVAS_SIZE), corner)
        offset = (CANVAS_SIZE - FIT_SIZE) // 2
        canvas.paste(fitted, (offset, offset))

    out_img = Image.alpha_composite(canvas, moldura).convert("RGB")
    buf = BytesIO()
    out_img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return buf.getvalue()


def load_manifest() -> dict[str, dict[str, str]]:
    if not MANIFEST_PATH.exists():
        return {"_meta": {}, "items": {}}
    try:
        data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        if "items" in data and isinstance(data["items"], dict):
            return data
    except Exception:  # noqa: BLE001
        pass
    return {"_meta": {}, "items": {}}


def build_feed_xml(
    records: list[dict[str, str]],
    updated_iso: str,
    title: str = "Andacco - Feed Complementar (Moldura + Grade)",
) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss xmlns:g="http://base.google.com/ns/1.0" version="2.0">',
        "  <channel>",
        f"    <title>{escape(title)}</title>",
        f"    <description>Atualizado em {escape(updated_iso)}</description>",
    ]
    for rec in records:
        pid = escape(rec["id"])
        img = rec.get("image_link", "")
        label = rec.get("custom_label_1", "")
        tags = [f"<g:id>{pid}</g:id>"]
        if label:
            tags.append(f"<g:custom_label_1>{escape(label)}</g:custom_label_1>")
        if img:
            tags.append(f"<g:image_link>{escape(img)}</g:image_link>")
        lines.append(f"    <item>{''.join(tags)}</item>")
    lines.extend(["  </channel>", "</rss>", ""])
    return "\n".join(lines)


def build_index_html(
    total: int,
    matched: int,
    generated: int,
    merchant_total: int,
    merchant_matched: int,
    updated_iso: str,
) -> str:
    merchant_block = ""
    if merchant_total > 0:
        merchant_block = f"""
    <hr style="margin: 20px 0; border: 0; border-top: 1px solid #e5e7eb;" />
    <h2>Google Merchant Center (Variantes)</h2>
    <ul>
      <li>Variantes no catalogo Merchant: <strong>{merchant_total}</strong></li>
      <li>Variantes com grade vinculada (<code>custom_label_1</code>): <strong>{merchant_matched}</strong></li>
    </ul>
    <a class="btn" href="./feed_merchant_grade.xml">Abrir feed_merchant_grade.xml</a>"""

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Andacco - Feeds Complementares</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 640px; margin: 48px auto; padding: 0 20px; color: #1f2937; }}
    .card {{ border: 1px solid #e5e7eb; border-radius: 12px; padding: 24px; background: #f9fafb; }}
    code {{ background: #e5e7eb; padding: 2px 6px; border-radius: 4px; }}
    a.btn {{ display: inline-block; margin-top: 12px; padding: 10px 16px; background: #111827; color: #fff; text-decoration: none; border-radius: 8px; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Feeds Complementares - Andacco</h1>
    <p>Ultima atualizacao: <strong>{escape(updated_iso)}</strong></p>
    <h2>Meta (Catalogo Pai + Moldura)</h2>
    <ul>
      <li>Produtos no catalogo: <strong>{total}</strong></li>
      <li>Com grade vinculada (<code>custom_label_1</code>): <strong>{matched}</strong></li>
      <li>Imagens geradas nesta execucao: <strong>{generated}</strong></li>
    </ul>
    <a class="btn" href="./feed_complementar.xml">Abrir feed_complementar.xml</a>{merchant_block}
  </div>
</body>
</html>
"""


def main() -> int:
    tray_url = os.getenv("TRAY_XML_URL", "").strip()
    grade_url = os.getenv("GRADE_XML_URL", "").strip()
    base_url = os.getenv("BASE_URL", "").strip().rstrip("/")

    if not tray_url or not grade_url:
        print("ERRO: defina TRAY_XML_URL e GRADE_XML_URL.", file=sys.stderr)
        return 1
    if not base_url:
        print("ERRO: defina BASE_URL (ex: https://usuario.github.io/repo).", file=sys.stderr)
        return 1

    limit = int(os.getenv("LIMIT", "0"))

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    IMGS_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    moldura, config_sig = load_moldura()
    print(f"Moldura carregada ({CANVAS_SIZE}x{CANVAS_SIZE}), FIT_SIZE={FIT_SIZE}, sig={config_sig}")

    tray_items = parse_tray_xml(fetch_bytes(tray_url, timeout=45))
    grade_map = parse_grade_xml(fetch_bytes(grade_url, timeout=45))

    if limit > 0:
        tray_items = tray_items[:limit]

    print(f"Tray itens: {len(tray_items)} | Grade itens: {len(grade_map)}")

    manifest = load_manifest()
    prev_config = manifest.get("_meta", {}).get("config_sig", "")
    prev_items: dict[str, dict[str, str]] = manifest.get("items", {})
    force_all = prev_config != config_sig

    to_process: list[dict[str, str]] = []
    active_files: set[str] = set()

    for item in tray_items:
        pid = item["id"]
        src_url = item["image_link"]
        fname = f"{safe_filename(pid)}.jpg"
        active_files.add(fname)
        out_path = IMGS_DIR / fname
        prev = prev_items.get(pid, {})
        needs_render = (
            bool(src_url)
            and (
                force_all
                or not out_path.exists()
                or prev.get("src_url") != src_url
            )
        )
        if needs_render:
            to_process.append({"id": pid, "src_url": src_url, "fname": fname})

    print(f"Imagens a gerar/atualizar: {len(to_process)} (force_all={force_all})")

    new_items_manifest: dict[str, dict[str, str]] = {}
    errors: list[str] = []

    def worker(task: dict[str, str]) -> tuple[str, str, str]:
        raw = fetch_bytes(task["src_url"], retries=3, timeout=30)
        jpg = render_composite(raw, moldura)
        out_path = IMGS_DIR / task["fname"]
        out_path.write_bytes(jpg)
        version = sha256_short(jpg)
        return task["id"], task["src_url"], version

    if to_process:
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            future_map = {pool.submit(worker, t): t for t in to_process}
            for fut in concurrent.futures.as_completed(future_map):
                t = future_map[fut]
                try:
                    pid, src_url, ver = fut.result()
                    new_items_manifest[pid] = {
                        "src_url": src_url,
                        "fname": t["fname"],
                        "v": ver,
                    }
                except Exception as err:  # noqa: BLE001
                    errors.append(f"id={t['id']}: {err}")

    # Remove imagens orfas de produtos que sairam do XML da Tray (somente em execucao completa)
    removed = 0
    if limit == 0:
        for existing in IMGS_DIR.glob("*.jpg"):
            if existing.name not in active_files:
                existing.unlink()
                removed += 1

    final_manifest_items: dict[str, dict[str, str]] = {}
    feed_records: list[dict[str, str]] = []
    matched_count = 0

    for item in tray_items:
        pid = item["id"]
        fname = f"{safe_filename(pid)}.jpg"
        out_path = IMGS_DIR / fname

        if pid in new_items_manifest:
            meta_entry = new_items_manifest[pid]
        elif pid in prev_items and out_path.exists():
            meta_entry = prev_items[pid]
        elif out_path.exists():
            meta_entry = {
                "src_url": item["image_link"],
                "fname": fname,
                "v": sha256_short(out_path.read_bytes()),
            }
        else:
            meta_entry = {}

        if meta_entry:
            final_manifest_items[pid] = meta_entry
            img_link = f"{base_url}/imgs/{fname}?v={meta_entry['v']}"
        else:
            img_link = item["image_link"]

        grade_label = grade_map.get(pid, "")
        if grade_label:
            matched_count += 1

        if img_link:
            feed_records.append(
                {
                    "id": pid,
                    "custom_label_1": grade_label,
                    "image_link": img_link,
                }
            )

    updated_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    MANIFEST_PATH.write_text(
        json.dumps(
            {
                "_meta": {
                    "config_sig": config_sig,
                    "fit_size": FIT_SIZE,
                    "updated_at": updated_iso,
                },
                "items": final_manifest_items,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    FEED_OUT_PATH.write_text(
        build_feed_xml(feed_records, updated_iso),
        encoding="utf-8",
    )

    merchant_url = os.getenv("MERCHANT_XML_URL", "").strip()
    merchant_total = 0
    merchant_matched = 0
    if merchant_url:
        variants = parse_merchant_variants(fetch_bytes(merchant_url, retries=3, timeout=60))
        if limit > 0:
            variants = variants[:limit]
        merchant_total = len(variants)
        merchant_records: list[dict[str, str]] = []
        for var in variants:
            label = grade_map.get(var["parent_id"], "")
            if label:
                merchant_matched += 1
                merchant_records.append({"id": var["id"], "custom_label_1": label})
        MERCHANT_FEED_OUT_PATH.write_text(
            build_feed_xml(
                merchant_records,
                updated_iso,
                title="Andacco - Feed Suplementar Merchant Center (Grade por Variante)",
            ),
            encoding="utf-8",
        )
        print(
            f"Merchant XML: {merchant_total} variantes | "
            f"{merchant_matched} com custom_label_1 -> {MERCHANT_FEED_OUT_PATH.name}"
        )

    INDEX_OUT_PATH.write_text(
        build_index_html(
            len(feed_records),
            matched_count,
            len(new_items_manifest),
            merchant_total,
            merchant_matched,
            updated_iso,
        ),
        encoding="utf-8",
    )

    print(
        f"Concluido: {len(feed_records)} itens no XML | "
        f"{matched_count} com custom_label_1 | "
        f"{len(new_items_manifest)} imagens geradas | "
        f"{removed} orfas removidas | {len(errors)} erros"
    )
    if errors:
        for e in errors[:20]:
            print("AVISO:", e, file=sys.stderr)
        if len(new_items_manifest) == 0 and len(errors) == len(to_process):
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
