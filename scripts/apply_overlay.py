#!/usr/bin/env python3
"""自前上乗せ辞書 (overlay) を data/sake.json へマージする。

正本は overlay/sake-overlay.json / overlay/whisky-overlay.json /
overlay/wine-overlay.json
(GitHub リポジトリ内では data/overlay/ 配下)。data/sake.json の
readingKana / aliases / description / products と、data/whisky.json の
nameJa / brandNameJa / readingKana / aliases は overlay からの生成物であり、
手で編集しない。

ウイスキー上乗せ (2026-12-24 つぐ決定): 蒸留所/ブランド単位の日本語名・
読みを配下の全商品へ継承し、日本銘柄は商品フルネームの nameJa も持つ。
ブランドと蒸留所の両方がある場合はブランドを主表示とし蒸留所名は
aliases へ (例外 brand=Nikka は蒸留所を主表示)。distillery/brand が
無い item は namePrefixEntries (商品名の前方一致) で補う。

ワイン上乗せ (2026-12-24 つぐ決定): 185,968件への個別付与ではなく、
産地・地区・生産者・品種・色・格付け・スタイル・国名の日本語辞書を
data/wine.json トップレベルの japaneseNames に埋め込む。アプリ側は
items[] の region / subRegion / producer 等で辞書引きし、配下全件へ
継承して検索・表示に使う (品種は name/wineName 内の部分一致)。

商品ID運用ルール (2026-12-24 つぐ決定、正本は overlay の
productSchema.idRules):
- 形式は <ブランドID>:product:<連番> (例: sake:109:product:1)。
- IDは不変。商品名・読み・仕様を直してもIDは変えず、振り直しもしない。
- 新規商品には、そのブランドで未使用の末尾連番を付ける。採番は
  overlay entry の nextProductSeq で管理し、商品を削除しても連番を
  戻さない (削除した商品のIDは再利用禁止・欠番のまま)。
- ブランド entry 自体は削除しない (商品が無くなっても products=[] と
  nextProductSeq を残す)。entry を消すと採番履歴が失われるため。
- ID未付与の商品があれば、このスクリプトが nextProductSeq から順に
  採番して overlay 正本へ書き戻す。既存IDは一切変更しない。

使い方:
  python3 scripts/apply_overlay.py
      # ID採番 (必要な場合のみ) + overlay を data/sake.json へマージ
  python3 scripts/apply_overlay.py --data-version 2026.12.24.5
      # 上記に加え manifest.json の dataVersion / generatedAt と
      # sake の sha256 / sizeBytes / updatedAt を更新する
  python3 scripts/apply_overlay.py --check
      # 書き込まず、採番・マージが必要かどうかだけ確認する

全ジャンル再生成 (scripts/build_data.py) でも同じマージが自動で走るため、
再生成で上乗せと商品IDは失われない。overlay だけ更新する場合は
build_data.py を回さず、このスクリプトを使う (ワイン等の再生成を避ける)。
"""
import argparse
import copy
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# ローカル控えは overlay/、GitHub リポジトリ内は data/overlay/ に置く。
OVERLAY_CANDIDATES = (ROOT / "overlay" / "sake-overlay.json",
                      ROOT / "data" / "overlay" / "sake-overlay.json")
WHISKY_OVERLAY_CANDIDATES = (ROOT / "overlay" / "whisky-overlay.json",
                             ROOT / "data" / "overlay" / "whisky-overlay.json")
SAKE_PATH = ROOT / "data" / "sake.json"
WHISKY_PATH = ROOT / "data" / "whisky.json"
WINE_OVERLAY_CANDIDATES = (ROOT / "overlay" / "wine-overlay.json",
                           ROOT / "data" / "overlay" / "wine-overlay.json")
WINE_PATH = ROOT / "data" / "wine.json"
WINE_DICTIONARIES = ("regions", "subRegions", "producers", "varieties",
                     "colors", "classifications", "styles", "countries")
WHISKY_MERGE_FIELDS = ("nameJa", "brandNameJa", "readingKana", "aliases")
MANIFEST_PATH = ROOT / "manifest.json"
# overlay から data/sake.json へ写す項目。これ以外 (brandName / brewery /
# source / verifiedAt / nextProductSeq 等) は正本側だけの管理情報。
MERGE_FIELDS = ("readingKana", "aliases", "description", "products")
ID_RE = re.compile(r"^(sake:[^:]+):product:([1-9][0-9]*)$")


def find_overlay_path(candidates=OVERLAY_CANDIDATES) -> Path:
    for path in candidates:
        if path.exists():
            return path
    raise SystemExit(f"overlay が見つかりません: {[str(p) for p in candidates]}")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump_overlay(path: Path, overlay) -> None:
    path.write_text(json.dumps(overlay, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def dump_sake(path: Path, doc) -> bytes:
    # 既存 data/sake.json の書式 (デフォルト区切り・末尾改行なし) を維持する。
    data = json.dumps(doc, ensure_ascii=False).encode("utf-8")
    path.write_bytes(data)
    return data


def assign_product_ids(overlay) -> int:
    """ID未付与の商品へ末尾連番を採番する。既存IDは変更しない。

    採番した件数を返す。形式不正・重複・ブランド不一致はエラーで止める
    (黙って振り直すと不変IDの約束が壊れるため)。
    """
    assigned = 0
    seen = set()
    for entry in overlay.get("entries", []):
        brand_id = entry.get("brandId")
        if not brand_id:
            raise SystemExit(f"brandId の無い overlay entry: {entry!r:.200}")
        products = entry.get("products") or []
        max_seq = 0
        for product in products:
            pid = product.get("id")
            if pid is None:
                continue
            m = ID_RE.match(pid) if isinstance(pid, str) else None
            if not m or m.group(1) != brand_id:
                raise SystemExit(f"商品IDの形式不正: {pid!r} (brandId={brand_id})")
            if pid in seen:
                raise SystemExit(f"商品IDが重複: {pid}")
            seen.add(pid)
            max_seq = max(max_seq, int(m.group(2)))
        next_seq = entry.get("nextProductSeq")
        if next_seq is None:
            next_seq = max_seq + 1
        if not isinstance(next_seq, int) or next_seq <= max_seq:
            raise SystemExit(
                f"nextProductSeq が不正: {brand_id} nextProductSeq={next_seq!r} "
                f"maxSeq={max_seq} (削除済みIDの再利用防止のため maxSeq より大きくすること)")
        for product in products:
            if product.get("id") is None:
                product["id"] = f"{brand_id}:product:{next_seq}"
                seen.add(product["id"])
                next_seq += 1
                assigned += 1
            # id を先頭キーに揃える (読みやすさのため。意味は変わらない)
            if next(iter(product)) != "id":
                reordered = {"id": product.pop("id")}
                reordered.update(product)
                product.clear()
                product.update(reordered)
        entry["nextProductSeq"] = next_seq
    return assigned


def merge_overlay_into_sake(doc, overlay) -> dict:
    """overlay の上乗せ項目を sake ドキュメントへ反映する (破壊的)。

    まず全 item から上乗せ項目を外してから写し直すので、overlay 側で
    消した項目・商品が data 側に残らない。overlay のブランドが
    data 側に無い場合はエラーで止める (黙って落とさない)。
    """
    items = {item["id"]: item for item in doc["items"]}
    for item in doc["items"]:
        for field in MERGE_FIELDS:
            item.pop(field, None)
    stats = {"entries": 0, "products": 0}
    for entry in overlay.get("entries", []):
        item = items.get(entry.get("brandId"))
        if item is None:
            raise SystemExit(f"overlay のブランドが data/sake.json に無い: {entry.get('brandId')}")
        for field in MERGE_FIELDS:
            if field in entry:
                item[field] = copy.deepcopy(entry[field])
        stats["entries"] += 1
        stats["products"] += len(entry.get("products") or [])
    return stats


def merge_overlay_into_whisky(doc, overlay) -> dict:
    """whisky overlay (日本語名・読み) を whisky ドキュメントへ反映する。

    まず全 item から上乗せ項目を外してから付け直す。overlay の itemEntry が
    data 側に無い場合はエラーで止める (黙って落とさない)。

    重複除外 (2026-12-25 つぐ決定): overlay の duplicateExclusions に
    ある excludedId は同一商品の重複として items から除く。アプリは
    未公開で除外IDを参照する既存記録が無いため、代表IDへの対応表
    (idAliases) は配布せず、アプリ側の寄せ対応も不要。再生成
    (build_data.py) でも同じ除外が走るため、重複は戻らない。
    除外IDの itemEntry は持たない。duplicateExclusions は、データ
    アップ時の既存ID削除チェック (validate_data.py) で許容する
    承認済み除外リストとしても使う。
    """
    exclusions = overlay.get("duplicateExclusions", [])
    id_aliases = {}
    for ex in exclusions:
        excluded, canonical = ex.get("excludedId"), ex.get("canonicalId")
        if not excluded or not canonical or excluded == canonical:
            raise SystemExit(f"duplicateExclusions が不正: {ex!r}")
        if excluded in id_aliases:
            raise SystemExit(f"duplicateExclusions の excludedId が重複: {excluded}")
        id_aliases[excluded] = canonical
    if set(id_aliases) & set(id_aliases.values()):
        raise SystemExit("duplicateExclusions の代表IDが別の除外IDになっている")
    doc["items"] = [i for i in doc["items"] if i["id"] not in id_aliases]
    remaining_ids = {item["id"] for item in doc["items"]}
    missing_canonical = set(id_aliases.values()) - remaining_ids
    if missing_canonical:
        raise SystemExit(f"duplicateExclusions の代表IDが data/whisky.json に無い: {sorted(missing_canonical)}")
    # 旧版で配布していた対応表は残さない (未公開のため不要)
    doc.pop("idAliases", None)
    dist = {e["matchDistillery"]: e for e in overlay.get("distilleryEntries", [])}
    brand = {e["matchBrand"]: e for e in overlay.get("brandEntries", [])}
    prefixes = overlay.get("namePrefixEntries", [])
    item_entries = {e["id"]: e for e in overlay.get("itemEntries", [])}
    ids = {item["id"] for item in doc["items"]}
    missing = set(item_entries) - ids
    if missing:
        raise SystemExit(f"whisky overlay の item が data/whisky.json に無い: {sorted(missing)}")
    stats = {"with_brand_name_ja": 0, "with_name_ja": 0, "with_reading": 0}
    for item in doc["items"]:
        for field in WHISKY_MERGE_FIELDS:
            item.pop(field, None)
        d_entry = dist.get(item.get("distillery"))
        b_entry = brand.get(item.get("brand"))
        p_entry = None
        if d_entry is None and b_entry is None:
            for cand in prefixes:
                if item["name"].startswith(cand["matchNamePrefix"]):
                    p_entry = cand
                    break
        # 主表示の決定: ブランド優先、ただし Nikka は蒸留所優先
        if b_entry is not None and item.get("brand") != "Nikka":
            primary, secondary = b_entry, d_entry
        elif d_entry is not None:
            primary, secondary = d_entry, b_entry
        else:
            primary, secondary = b_entry or p_entry, None
        aliases = []
        for entry in (primary, secondary, p_entry):
            if entry:
                for alias in entry.get("aliases", []):
                    if alias not in aliases:
                        aliases.append(alias)
        if secondary and secondary.get("nameJa") and secondary["nameJa"] not in aliases:
            aliases.append(secondary["nameJa"])
        if secondary and secondary.get("readingKana") and secondary["readingKana"] not in aliases:
            aliases.append(secondary["readingKana"])
        i_entry = item_entries.get(item["id"])
        if i_entry:
            item["nameJa"] = i_entry["nameJa"]
            for alias in i_entry.get("aliases", []):
                if alias not in aliases:
                    aliases.append(alias)
            stats["with_name_ja"] += 1
        if primary:
            item["brandNameJa"] = primary["nameJa"]
            stats["with_brand_name_ja"] += 1
        reading = (i_entry or {}).get("readingKana") or (primary or {}).get("readingKana")
        if reading:
            item["readingKana"] = reading
            stats["with_reading"] += 1
        aliases = [a for a in aliases if a not in (item.get("brandNameJa"), item.get("nameJa"))]
        if aliases:
            item["aliases"] = aliases
    return stats


def merge_overlay_into_wine(doc, overlay) -> dict:
    """wine overlay (日本語辞書) を wine ドキュメントへ反映する。

    トップレベル japaneseNames に辞書をそのまま埋め込む (items は不変)。
    辞書キーが items 側に実在しない場合はエラーで止める (黙って落とさない)。
    varieties は name/wineName 内の部分一致で実在確認する。
    """
    field_of = {"regions": "region", "subRegions": "subRegion",
                "producers": "producer", "colors": "color",
                "classifications": "classification", "styles": "style",
                "countries": "country"}
    stats = {}
    for dict_name in WINE_DICTIONARIES:
        entries = overlay.get(dict_name, {})
        for key, value in entries.items():
            if not (isinstance(value, dict) and value.get("nameJa")
                    and value.get("readingKana")):
                raise SystemExit(f"wine overlay {dict_name}[{key!r}] に nameJa/readingKana が無い")
        if dict_name == "varieties":
            names = [f"{i.get('name','')} {i.get('wineName','')}" for i in doc["items"]]
            missing = [k for k in entries if not any(k in n for n in names)]
        else:
            present = {i.get(field_of[dict_name]) for i in doc["items"]}
            missing = [k for k in entries if k not in present]
        if missing:
            raise SystemExit(f"wine overlay {dict_name} のキーが data/wine.json に無い: {missing[:10]}")
        stats[dict_name] = len(entries)
    doc["japaneseNames"] = {name: copy.deepcopy(overlay.get(name, {}))
                            for name in WINE_DICTIONARIES}
    return stats


def update_manifest(data_version: str, sake_bytes: bytes, item_count: int,
                    whisky_bytes: bytes = None, whisky_count: int = None,
                    wine_bytes: bytes = None, wine_count: int = None) -> None:
    manifest = load_json(MANIFEST_PATH)
    now = datetime.now(timezone.utc)
    manifest["dataVersion"] = data_version
    manifest["generatedAt"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    updates = {"sake": (sake_bytes, item_count)}
    if whisky_bytes is not None:
        updates["whisky"] = (whisky_bytes, whisky_count)
    if wine_bytes is not None:
        updates["wine"] = (wine_bytes, wine_count)
    for entry in manifest["files"]:
        if entry["genre"] in updates:
            data, count = updates[entry["genre"]]
            entry["sha256"] = hashlib.sha256(data).hexdigest()
            entry["sizeBytes"] = len(data)
            entry["itemCount"] = count
            entry["updatedAt"] = now.strftime("%Y-%m-%d")
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-version", default=None,
                        help="manifest の dataVersion をこの版に上げ、sake のハッシュ等を更新する")
    parser.add_argument("--check", action="store_true",
                        help="書き込まず、採番・マージの要否だけ確認する")
    args = parser.parse_args()

    overlay_path = find_overlay_path()
    overlay = load_json(overlay_path)
    overlay_before = json.dumps(overlay, ensure_ascii=False, sort_keys=True)
    assigned = assign_product_ids(overlay)
    overlay_changed = json.dumps(overlay, ensure_ascii=False, sort_keys=True) != overlay_before

    doc = load_json(SAKE_PATH)
    stats = merge_overlay_into_sake(doc, overlay)
    sake_bytes = json.dumps(doc, ensure_ascii=False).encode("utf-8")
    sake_changed = sake_bytes != SAKE_PATH.read_bytes()

    whisky_overlay = load_json(find_overlay_path(WHISKY_OVERLAY_CANDIDATES))
    whisky_doc = load_json(WHISKY_PATH)
    w_stats = merge_overlay_into_whisky(whisky_doc, whisky_overlay)
    # 既存 data/whisky.json の書式 (separators + 末尾改行) を維持する
    whisky_bytes = (json.dumps(whisky_doc, ensure_ascii=False,
                                separators=(",", ":")) + "\n").encode("utf-8")
    whisky_changed = whisky_bytes != WHISKY_PATH.read_bytes()

    wine_overlay = load_json(find_overlay_path(WINE_OVERLAY_CANDIDATES))
    wine_doc = load_json(WINE_PATH)
    wine_stats = merge_overlay_into_wine(wine_doc, wine_overlay)
    wine_bytes = (json.dumps(wine_doc, ensure_ascii=False,
                              separators=(",", ":")) + "\n").encode("utf-8")
    wine_changed = wine_bytes != WINE_PATH.read_bytes()

    total_products = stats["products"]
    print(f"overlay: {stats['entries']} entries, products {total_products}, "
          f"新規採番 {assigned} 件")
    print(f"whisky overlay: brandNameJa {w_stats['with_brand_name_ja']} 件, "
          f"nameJa {w_stats['with_name_ja']} 件, readingKana {w_stats['with_reading']} 件")
    print("wine overlay: " + ", ".join(f"{k} {v}" for k, v in wine_stats.items()))
    if args.check:
        if overlay_changed or sake_changed or whisky_changed or wine_changed:
            print("NG: 採番またはマージが未反映 (apply_overlay.py を実行すること)")
            return 1
        print("OK: overlay と data/sake.json / data/whisky.json / data/wine.json は一致")
        return 0

    if overlay_changed:
        dump_overlay(overlay_path, overlay)
        print(f"{overlay_path.relative_to(ROOT)}: 更新")
    if sake_changed:
        SAKE_PATH.write_bytes(sake_bytes)
        print(f"data/sake.json: 更新 ({len(sake_bytes)} bytes)")
    if whisky_changed:
        WHISKY_PATH.write_bytes(whisky_bytes)
        print(f"data/whisky.json: 更新 ({len(whisky_bytes)} bytes)")
    if wine_changed:
        WINE_PATH.write_bytes(wine_bytes)
        print(f"data/wine.json: 更新 ({len(wine_bytes)} bytes)")
    if not overlay_changed and not sake_changed and not whisky_changed and not wine_changed:
        print("変更なし")
    if args.data_version:
        update_manifest(args.data_version, sake_bytes, len(doc["items"]),
                        whisky_bytes, len(whisky_doc["items"]),
                        wine_bytes, len(wine_doc["items"]))
        print(f"manifest.json: dataVersion={args.data_version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
