#!/usr/bin/env python3
"""Nomistory 銘柄辞書データ生成スクリプト。

公式配布元から取得し、照合に要る項目のみの軽量JSONへ変換する。
- 日本酒: さけのわデータ API (https://muro.sakenowa.com/sakenowa-data/)
- ウイスキー: Uisge Beatha Open Datasets (https://uisgebeatha.co.uk/data/open-datasets/)
- ワイン: LWIN (Liv-ex)。公式ダウンロードはフォーム経由のため自動取得しない。
  取得した公式ファイル (CSV/XLSX) を raw/ に置くと変換する。
    例: raw/lwin.csv / raw/lwin.xlsx
  ファイルが無い場合は wine.json を空 (items=[]) で生成し、警告を出す。

使い方:
  python3 scripts/build_data.py            # 取得して生成
  python3 scripts/build_data.py --offline  # raw/ のキャッシュから生成

生成物: data/sake.json, data/wine.json, data/whisky.json, manifest.json
ライセンス文面は licenses/ に取得時点のものを保存する (別途手動確認推奨)。

自前上乗せ辞書 (overlay/sake-overlay.json / overlay/whisky-overlay.json /
 overlay/wine-overlay.json、
GitHub リポジトリ内では data/overlay/ 配下) は生成後に自動で
 data/sake.json / data/whisky.json / data/wine.json へマージされる (scripts/apply_overlay.py)。商品の不変IDも overlay 正本で
保持・採番されるため、再生成で上乗せとIDは失われない。overlay だけ
更新する場合は build_data.py を回さず apply_overlay.py を使うこと。
注意: raw/lwin.xlsx が無い環境で実行すると wine.json が空で上書きされる。
"""
import argparse
import csv
import hashlib
import io
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "raw"
DATA = ROOT / "data"
SCHEMA_VERSION = 1
UA = "Nomistory-data-builder/1.0 (+https://github.com/unacasita-apps/nomistory)"

SAKE_API = "https://muro.sakenowa.com/sakenowa-data/api"
UISGE_BASE = "https://uisgebeatha.co.uk/data"


def fetch(url: str, cache_name: str, offline: bool) -> bytes:
    cache = RAW / cache_name
    if offline:
        if not cache.exists():
            raise SystemExit(f"offline cache missing: {cache}")
        return cache.read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    RAW.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(data)
    return data


def fetch_json(url: str, cache_name: str, offline: bool):
    return json.loads(fetch(url, cache_name, offline).decode("utf-8"))


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def dump(path: Path, obj) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
    data = text.encode("utf-8")
    path.write_bytes(data)
    return data


# ---------------------------------------------------------------- 日本酒
SAKE_TYPE_RULES = [
    ("純米大吟醸", "junmai-daiginjo"),
    ("大吟醸", "daiginjo"),
    ("純米吟醸", "junmai-ginjo"),
    ("吟醸", "ginjo"),
    ("特別純米", "tokubetsu-junmai"),
    ("純米", "junmai"),
    ("本醸造", "honjozo"),
    ("にごり", "nigori"),
    ("濁り", "nigori"),
    ("スパークリング", "sparkling"),
    ("発泡", "sparkling"),
    ("生酒", "nama"),
    ("生原酒", "nama"),
]


def build_sake(offline: bool, retrieved: str) -> dict:
    areas = {a["id"]: a["name"] for a in fetch_json(f"{SAKE_API}/areas", "sake-areas.json", offline)["areas"]}
    brands = fetch_json(f"{SAKE_API}/brands", "sake-brands.json", offline)["brands"]
    breweries = {b["id"]: b for b in fetch_json(f"{SAKE_API}/breweries", "sake-breweries.json", offline)["breweries"]}
    charts = {c["brandId"]: c for c in fetch_json(f"{SAKE_API}/flavor-charts", "sake-flavor-charts.json", offline)["flavorCharts"]}
    tag_names = {t["id"]: t["tag"] for t in fetch_json(f"{SAKE_API}/flavor-tags", "sake-flavor-tags.json", offline)["tags"]}
    brand_tags = {t["brandId"]: t["tagIds"] for t in fetch_json(f"{SAKE_API}/brand-flavor-tags", "sake-brand-flavor-tags.json", offline)["flavorTags"]}

    items = []
    for brand in sorted(brands, key=lambda b: b["id"]):
        item = {
            "id": f"sake:{brand['id']}",
            "sourceId": str(brand["id"]),
            "name": brand["name"],
            "country": "JP",
        }
        brewery = breweries.get(brand.get("breweryId"))
        if brewery:
            item["brewery"] = brewery["name"]
            item["producer"] = brewery["name"]
            area = areas.get(brewery.get("areaId"))
            if area and area != "その他":
                item["prefecture"] = area
                item["region"] = area
        chart = charts.get(brand["id"])
        if chart:
            # f1華やか f2芳醇 f3重厚 f4穏やか f5ドライ f6軽快 (0.0-1.0)
            item["flavor"] = {
                "floral": round(chart["f1"], 4),
                "rich": round(chart["f2"], 4),
                "heavy": round(chart["f3"], 4),
                "mild": round(chart["f4"], 4),
                "dry": round(chart["f5"], 4),
                "light": round(chart["f6"], 4),
            }
        tags = [tag_names[t] for t in brand_tags.get(brand["id"], []) if t in tag_names]
        if tags:
            item["tags"] = tags
        sake_type = "other"
        for keyword, code in SAKE_TYPE_RULES:
            if keyword in brand["name"]:
                sake_type = code
                item["style"] = keyword
                break
        item["sakeType"] = sake_type
        items.append(item)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "genre": "sake",
        "generatedAt": now_iso(),
        "source": {
            "name": "さけのわデータ",
            "license": "無料・商用可・加工可、帰属表示必須 (licenses/sakenowa.md 参照)",
            "retrievedAt": retrieved,
            "url": "https://muro.sakenowa.com/sakenowa-data/",
        },
        "items": items,
    }


# ---------------------------------------------------------------- ウイスキー
COUNTRY_ISO = {
    "scotland": "GB", "england": "GB", "wales": "GB", "usa": "US",
    "ireland": "IE", "japan": "JP", "india": "IN", "taiwan": "TW",
    "australia": "AU", "finland": "FI", "canada": "CA", "new-zealand": "NZ",
    "france": "FR", "denmark": "DK", "israel": "IL", "sweden": "SE",
    "germany": "DE", "netherlands": "NL",
}
WHISKY_TYPE = {
    "single-malt": "single-malt", "blended-malt": "blended-malt",
    "blended": "blended", "bourbon": "bourbon", "rye": "rye",
    "grain": "grain", "single-grain": "grain", "blended-grain": "grain",
}
PEAT = {
    "unpeated": "none", "lightly-peated": "light",
    "peated": "medium", "heavily-peated": "heavy",
}


def humanize(slug: str) -> str:
    return " ".join(w.capitalize() for w in slug.split("-"))


def build_whisky(offline: bool, retrieved: str) -> dict:
    bottles_doc = fetch_json(f"{UISGE_BASE}/open-bottles.json", "uisge-open-bottles.json", offline)
    fetch_json(f"{UISGE_BASE}/open-distilleries.json", "uisge-open-distilleries.json", offline)
    manifest_doc = fetch_json(f"{UISGE_BASE}/datasets.json", "uisge-datasets.json", offline)
    release = bottles_doc.get("release") or manifest_doc.get("release")

    items = []
    for row in sorted(bottles_doc["rows"], key=lambda r: r["bottle_id"]):
        item = {
            "id": f"whisky:{row['bottle_id']}",
            "sourceId": str(row["bottle_id"]),
            "name": row["name"],
        }
        if row.get("distillery_name"):
            item["distillery"] = row["distillery_name"]
            item["producer"] = row["distillery_name"]
        if row.get("brand"):
            item["brand"] = humanize(row["brand"][0])
        if row.get("region"):
            item["region"] = humanize(row["region"][0])
        if row.get("country"):
            iso = COUNTRY_ISO.get(row["country"][0])
            if iso:
                item["country"] = iso
        styles = row.get("style") or []
        if styles:
            item["whiskyType"] = WHISKY_TYPE.get(styles[0], "other")
            item["style"] = styles[0]
        if row.get("age_years"):
            item["ageYears"] = row["age_years"]
        if row.get("abv_percent"):
            item["abv"] = row["abv_percent"]
        smoke = row.get("smoke") or []
        if smoke and smoke[0] in PEAT:
            item["peatLevel"] = PEAT[smoke[0]]
        casks = row.get("cask") or []
        if casks:
            item["caskType"] = casks[0].removesuffix("-cask")
        tags = []
        for field in ("style", "country", "region", "brand", "smoke", "cask", "bottling"):
            tags.extend(row.get(field) or [])
        if tags:
            item["tags"] = sorted(set(tags))
        items.append(item)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "genre": "whisky",
        "generatedAt": now_iso(),
        "source": {
            "name": "Uisge Beatha Open Datasets",
            "license": "CC BY 4.0 (licenses/uisge-beatha.md 参照)",
            "retrievedAt": retrieved,
            "release": release,
            "url": "https://uisgebeatha.co.uk/data/open-datasets/",
        },
        "items": items,
    }


# ---------------------------------------------------------------- ワイン (LWIN)
# 公式ダウンロード (https://www.liv-ex.com/lwin-database-download/) はフォーム経由。
# 取得した公式ファイルを raw/lwin.csv または raw/lwin.xlsx に置くと変換する。
LWIN_COLUMNS = {
    "lwin": ["lwin", "lwin7", "lwin-7", "code"],
    "status": ["status"],
    "type": ["type"],
    "subType": ["sub_type", "sub type", "sub-type"],
    "name": ["display_name", "display name", "displayname", "wine name", "name", "wine"],
    "producerTitle": ["producer_title", "producer title"],
    "producer": ["producer_name", "producer", "producer name", "winery", "estate"],
    "wineName": ["wine", "wine name", "cuvee", "cuvée", "label"],
    "region": ["region"],
    "subRegion": ["sub_region", "sub region", "sub-region", "subregion", "appellation", "village"],
    "country": ["country"],
    "color": ["colour", "color"],
    "designation": ["designation"],
    "classification": ["classification", "class"],
    "grapeVarieties": ["grape", "grape variety", "grape varieties", "variety"],
}
# LWIN収録方針: STATUS=Live かつ TYPE が Wine / Fortified Wine のみ。
# Spirit (ウイスキー等は別辞書) / Other / Cider / Beer と、Combined・Deleted
# (統合・削除済みID) は除外する。
WINE_TYPES = {"Wine", "Fortified Wine"}
COUNTRY_ISO_WINE = {
    "France": "FR", "United States": "US", "Italy": "IT", "Australia": "AU",
    "Spain": "ES", "Germany": "DE", "South Africa": "ZA", "Portugal": "PT",
    "Argentina": "AR", "New Zealand": "NZ", "Austria": "AT", "Chile": "CL",
    "Canada": "CA", "Switzerland": "CH", "United Kingdom": "GB",
    "Luxembourg": "LU", "Mexico": "MX", "Greece": "GR", "Hungary": "HU",
    "Slovenia": "SI", "Lebanon": "LB", "Israel": "IL", "Georgia": "GE",
    "Moldova": "MD", "Croatia": "HR", "China": "CN", "Japan": "JP",
    "Denmark": "DK", "Bulgaria": "BG", "Ukraine": "UA", "Uruguay": "UY",
    "Romania": "RO", "Morocco": "MA", "Slovakia": "SK", "Brazil": "BR",
    "Armenia": "AM", "Netherlands": "NL", "North Macedonia": "MK",
    "Belgium": "BE", "Czech Republic": "CZ", "Cyprus": "CY", "Turkey": "TR",
    "Serbia": "RS", "Thailand": "TH", "Peru": "PE",
    "Bosnia and Herzegovina": "BA", "Malta": "MT", "India": "IN",
    "Sweden": "SE", "Poland": "PL", "Syria": "SY", "Hong Kong": "HK",
    "Tunisia": "TN", "Russian Federation": "RU", "Bhutan": "BT",
    "Montenegro": "ME", "Indonesia": "ID", "Ecuador": "EC", "Albania": "AL",
}
COLOR_MAP = {
    "red": "red", "white": "white", "rose": "rose", "rosé": "rose",
    "sparkling": "sparkling", "fortified": "fortified",
}


def read_lwin_rows(path: Path) -> list[dict]:
    if path.suffix.lower() == ".xlsx":
        import openpyxl  # 任意依存。xlsx変換時のみ必要
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        header = [str(h).strip() if h is not None else "" for h in rows[0]]
        return [dict(zip(header, r)) for r in rows[1:] if any(v is not None for v in r)]
    text = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            decoded = text.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        decoded = text.decode("utf-8", errors="replace")
    return list(csv.DictReader(io.StringIO(decoded)))


def build_wine(retrieved: str) -> dict:
    source_file = next((p for p in (RAW / "lwin.csv", RAW / "lwin.xlsx") if p.exists()), None)
    items = []
    if source_file is None:
        print("WARNING: raw/lwin.csv / raw/lwin.xlsx が無いため wine.json は空で生成します。"
              "公式ページ https://www.liv-ex.com/lwin-database-download/ から取得して raw/ に置いてください。",
              file=sys.stderr)
    else:
        rows = read_lwin_rows(source_file)
        if rows:
            header_map = {}
            lower_keys = {str(k).strip().lower(): k for k in rows[0].keys() if k}
            for field, candidates in LWIN_COLUMNS.items():
                for cand in candidates:
                    if cand in lower_keys:
                        header_map[field] = lower_keys[cand]
                        break
            if "lwin" not in header_map or "name" not in header_map:
                raise SystemExit(f"LWINファイルの列を特定できません: {list(rows[0].keys())}")
            for row in rows:
                def val(field):
                    key = header_map.get(field)
                    v = row.get(key) if key else None
                    if v in (None, ""):
                        return None
                    v = str(v).strip()
                    return None if v in ("", "NA") else v
                if val("status") not in (None, "Live"):
                    continue
                if val("type") not in (None, *WINE_TYPES):
                    continue
                lwin = val("lwin")
                name = val("name")
                if not lwin or not name:
                    continue
                lwin = lwin.removesuffix(".0")
                item = {
                    "id": f"wine:{lwin}",
                    "sourceId": lwin,
                    "lwin": lwin,
                    "name": name,
                }
                producer = val("producer")
                title = val("producerTitle")
                if producer:
                    item["producer"] = f"{title} {producer}" if title else producer
                for field in ("wineName", "region", "subRegion", "classification"):
                    v = val(field)
                    if v:
                        item[field] = v
                country = val("country")
                if country:
                    iso = COUNTRY_ISO_WINE.get(country) or (country.upper() if len(country) == 2 else None)
                    if iso:
                        item["country"] = iso
                sub_type = val("subType")
                if sub_type and sub_type != "Still":
                    item["style"] = sub_type
                color = val("color")
                if color:
                    item["color"] = COLOR_MAP.get(color.lower(), "other")
                elif val("type") == "Fortified Wine":
                    item["color"] = "fortified"
                if sub_type == "Sparkling":
                    item["color"] = "sparkling"
                grapes = val("grapeVarieties")
                if grapes:
                    item["grapeVarieties"] = [g.strip() for g in grapes.replace(";", ",").split(",") if g.strip()]
                items.append(item)
            items.sort(key=lambda i: i["lwin"])

    return {
        "schemaVersion": SCHEMA_VERSION,
        "genre": "wine",
        "generatedAt": now_iso(),
        "source": {
            "name": "LWIN (Liv-ex)",
            "license": "Creative Commons Attribution 4.0 International (CC BY 4.0) (licenses/lwin.md 参照)",
            "retrievedAt": retrieved if items else None,
            "url": "https://www.liv-ex.com/lwin/",
            "status": "converted" if items else "not-retrieved: official download is form-gated; place raw/lwin.csv or raw/lwin.xlsx and re-run",
        },
        "items": items,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="raw/ キャッシュから生成する")
    parser.add_argument("--data-version", default=None,
                        help="データ版 (例 2026.12.23.1)。省略時は日付から自動生成")
    args = parser.parse_args()

    retrieved = today()
    docs = {
        "sake": build_sake(args.offline, retrieved),
        "wine": build_wine(retrieved),
        "whisky": build_whisky(args.offline, retrieved),
    }

    # 自前上乗せ辞書をマージする (商品IDの採番・保持を含む)。
    # これが無いと再生成で読み・商品・説明文・商品IDが消える。
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from apply_overlay import (WHISKY_OVERLAY_CANDIDATES, WINE_OVERLAY_CANDIDATES,
                               assign_product_ids, dump_overlay,
                               find_overlay_path, load_json,
                               merge_overlay_into_sake,
                               merge_overlay_into_whisky,
                               merge_overlay_into_wine)
    overlay_path = find_overlay_path()
    overlay = load_json(overlay_path)
    overlay_before = json.dumps(overlay, ensure_ascii=False, sort_keys=True)
    assigned = assign_product_ids(overlay)
    if json.dumps(overlay, ensure_ascii=False, sort_keys=True) != overlay_before:
        dump_overlay(overlay_path, overlay)
    stats = merge_overlay_into_sake(docs["sake"], overlay)
    print(f"overlay: {stats['entries']} entries, products {stats['products']}, "
          f"新規採番 {assigned} 件")
    whisky_overlay = load_json(find_overlay_path(WHISKY_OVERLAY_CANDIDATES))
    w_stats = merge_overlay_into_whisky(docs["whisky"], whisky_overlay)
    print(f"whisky overlay: brandNameJa {w_stats['with_brand_name_ja']} 件, "
          f"nameJa {w_stats['with_name_ja']} 件")
    if docs["wine"]["items"]:
        wine_overlay = load_json(find_overlay_path(WINE_OVERLAY_CANDIDATES))
        wine_stats = merge_overlay_into_wine(docs["wine"], wine_overlay)
        print("wine overlay: " + ", ".join(f"{k} {v}" for k, v in wine_stats.items()))

    files = []
    for genre, doc in docs.items():
        data = dump(DATA / f"{genre}.json", doc)
        files.append({
            "genre": genre,
            "path": f"data/{genre}.json",
            "sha256": hashlib.sha256(data).hexdigest(),
            "sizeBytes": len(data),
            "itemCount": len(doc["items"]),
            "updatedAt": retrieved,
        })
        print(f"{genre}: {len(doc['items'])} items, {len(data)} bytes")

    manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "dataVersion": args.data_version or f"{retrieved.replace('-', '.')}.1",
        "generatedAt": now_iso(),
        "minAppVersion": "1.0.0",
        "files": files,
    }
    dump(ROOT / "manifest.json", manifest)
    print(f"manifest.json: dataVersion={manifest['dataVersion']}")


if __name__ == "__main__":
    main()
