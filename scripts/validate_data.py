#!/usr/bin/env python3
"""生成済み辞書JSONとmanifestの整合性検証。

- JSON妥当性、schemaVersion、genre
- id の一意性と形式 (<genre>:<sourceId>)
- name 必須
- manifest の sha256 / sizeBytes / itemCount と実ファイルの一致
- 商品IF（2026-12-24確定）: products[] の項目・specs項目名の固定、
  未投入の任意項目（description / image / note / specs）はキー省略
  （空文字・空オブジェクト禁止。image省略＝noimage）
- 商品ID（2026-12-24確定）: 全商品に不変ID <ブランドID>:product:<連番>
  が必須で、ブランド一致・全体で一意。overlay の nextProductSeq は
  既存最大連番より大きいこと（削除済みIDの再利用防止）
- overlay正本と data/sake.json の上乗せ項目（readingKana / aliases /
  description / products）の一致
- wine overlay正本と data/wine.json の japaneseNames の一致、辞書キーの実在
- whisky overlay正本と data/whisky.json の上乗せ項目（nameJa /
  brandNameJa / readingKana / aliases）の一致、日本銘柄 nameJa の存在
- 重複チェック（2026-12-25 つぐ決定、データアップ時必須）:
  nameJa の重複（ジャンル内）と、同一ブランド内の商品名重複を
  エラーにする。日本酒は商品名＝ブランド名（検索で同名2件になる）
  と、同名＋同蔵元＋同都道府県（真の重複疑い）もエラーにする。
  同名でも蔵元・都道府県が違うものは別銘柄として許容し、件数を
  表示する（検索結果では蔵元・都道府県で区別表示する前提）
- 既存ID削除チェック（同上、データアップ時必須）:
  --previous-dir に前版データ（data/<genre>.json を含むディレクトリ）
  を渡すと、前版にあったID（銘柄ID・商品ID）が次版で消えていないか
  比較する。overlay の duplicateExclusions にある承認済み重複除外
  だけ許容し、それ以外が消えていたらエラーで止める。
  アップ前は必ず前版を退避して --previous-dir 付きで実行すること
"""
import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PRODUCT_KEYS = {"id", "name", "readingKana", "description", "image", "note",
                "specs", "source", "verifiedAt"}
PRODUCT_ID_RE = re.compile(r"^(sake:[^:]+):product:([1-9][0-9]*)$")
MERGE_FIELDS = ("readingKana", "aliases", "description", "products")
# specs項目名は固定（overlay/sake-overlay.json の productSchema.specsKeys と一致させる）
SPECS_KEYS = {
    # 日本酒
    "sakeType", "polishingRatio", "abv", "alcohol", "sakeMeterValue",
    "acidity", "rice", "yeast", "method", "volumeMl",
    # ワイン
    "grapeVarieties", "classification", "color",
    # ウイスキー
    "ageYears", "peatLevel", "caskType",
}


def check_products(products, where, errors, brand_id=None, seen_ids=None):
    """商品IF検証。件数サマリを返す。"""
    stats = {"products": 0, "specs": 0, "description": 0, "image": 0, "with_id": 0}
    for p in products or []:
        stats["products"] += 1
        pid = p.get("id")
        m = PRODUCT_ID_RE.match(pid) if isinstance(pid, str) else None
        if not m:
            errors.append(f"{where}: product id missing/bad format: {pid!r} ({p.get('name')})")
        else:
            stats["with_id"] += 1
            if brand_id is not None and m.group(1) != brand_id:
                errors.append(f"{where}: product id brand mismatch: {pid} != {brand_id}")
            if seen_ids is not None:
                if pid in seen_ids:
                    errors.append(f"{where}: duplicate product id: {pid}")
                seen_ids.add(pid)
        unknown = set(p) - PRODUCT_KEYS
        if unknown:
            errors.append(f"{where}: unknown product keys {sorted(unknown)}: {p.get('name')}")
        if not (p.get("name") or "").strip():
            errors.append(f"{where}: product without name")
        if "readingKana" not in p:
            errors.append(f"{where}: product without readingKana key: {p.get('name')}")
        for key in ("description", "image", "note"):
            if key in p:
                stats[key] = stats.get(key, 0) + 1 if key in stats else 1
                if not isinstance(p[key], str) or not p[key].strip():
                    errors.append(f"{where}: product {key} must be non-empty string "
                                  f"(omit key when unset): {p.get('name')}")
        if "specs" in p:
            stats["specs"] += 1
            specs = p["specs"]
            if not isinstance(specs, dict) or not specs:
                errors.append(f"{where}: product specs must be non-empty object "
                              f"(omit key when empty): {p.get('name')}")
            else:
                unknown_specs = set(specs) - SPECS_KEYS
                if unknown_specs:
                    errors.append(f"{where}: unknown specs keys {sorted(unknown_specs)}: {p.get('name')}")
                for k, v in specs.items():
                    if v is None or (isinstance(v, str) and not v.strip()):
                        errors.append(f"{where}: specs.{k} is empty (omit key): {p.get('name')}")
    return stats


def approved_excluded_ids():
    """overlay の duplicateExclusions（承認済み重複除外）のID集合。"""
    ids = set()
    for name in ("sake-overlay.json", "whisky-overlay.json", "wine-overlay.json"):
        path = next((q for q in (ROOT / "overlay" / name,
                                 ROOT / "data" / "overlay" / name)
                     if q.exists()), None)
        if path is not None:
            overlay = json.loads(path.read_text(encoding="utf-8"))
            ids.update(e["excludedId"]
                       for e in overlay.get("duplicateExclusions", []))
    return ids


def load_previous_ids(previous_dir):
    """前版ディレクトリからジャンル別ID集合と商品ID集合を読む。"""
    base = Path(previous_dir)
    result = {}
    product_ids = set()
    for genre in ("sake", "wine", "whisky"):
        path = next((q for q in (base / "data" / f"{genre}.json",
                                 base / f"{genre}.json") if q.exists()), None)
        if path is None:
            raise SystemExit(f"--previous-dir に {genre}.json が無い: {base}")
        doc = json.loads(path.read_text(encoding="utf-8"))
        result[genre] = {i["id"] for i in doc["items"]}
        for item in doc["items"]:
            product_ids.update(pr["id"] for pr in item.get("products") or []
                               if pr.get("id"))
    return result, product_ids


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous-dir", default=None,
                        help="前版データのディレクトリ。渡すと既存ID削除"
                             "チェックを行う（データアップ時は必須）")
    args = parser.parse_args()
    errors = []
    current_ids = {}
    current_product_ids = set()
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    sake_items = None
    for entry in manifest["files"]:
        path = ROOT / entry["path"]
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            errors.append(f"{entry['path']}: sha256 mismatch")
        if len(data) != entry["sizeBytes"]:
            errors.append(f"{entry['path']}: sizeBytes mismatch")
        doc = json.loads(data.decode("utf-8"))
        if doc["genre"] != entry["genre"]:
            errors.append(f"{entry['path']}: genre mismatch")
        if doc["schemaVersion"] != manifest["schemaVersion"]:
            errors.append(f"{entry['path']}: schemaVersion mismatch")
        items = doc["items"]
        if len(items) != entry["itemCount"]:
            errors.append(f"{entry['path']}: itemCount mismatch")
        ids = [i["id"] for i in items]
        current_ids[entry["genre"]] = set(ids)
        if len(ids) != len(set(ids)):
            errors.append(f"{entry['path']}: duplicate ids")
        # 重複チェック: nameJa が同じ銘柄が複数あれば重複疑いとして止める
        name_ja_counts = collections.Counter(
            i["nameJa"] for i in items if i.get("nameJa"))
        for name_ja, count in sorted(name_ja_counts.items()):
            if count > 1:
                dup_ids = [i["id"] for i in items if i.get("nameJa") == name_ja]
                errors.append(f"{entry['path']}: duplicate nameJa "
                              f"{name_ja!r} x{count}: {dup_ids}")
        for item in items:
            product_names = collections.Counter(
                pr["name"] for pr in item.get("products") or [])
            for pname, count in sorted(product_names.items()):
                if count > 1:
                    errors.append(f"{entry['path']}:{item['id']}: duplicate "
                                  f"product name {pname!r} x{count}")
            current_product_ids.update(
                pr["id"] for pr in item.get("products") or [] if pr.get("id"))
            # 日本酒: 商品名＝ブランド名は検索で同名2件になるため禁止。
            # 特定名称等を付けた商品名にするか、ブランド自体と同一なら
            # 商品エントリを持たない（除外は duplicateExclusions に記録）
            if entry["genre"] == "sake":
                for pr in item.get("products") or []:
                    if pr.get("name") == item.get("name"):
                        errors.append(
                            f"{entry['path']}:{item['id']}: product name "
                            f"equals brand name {pr['name']!r} ({pr.get('id')})")
        if entry["genre"] == "sake":
            # 同名銘柄: 同蔵元＋同都道府県は真の重複疑いとして止める。
            # 蔵元・都道府県が違う同名は別銘柄（男山・菊水等）として許容
            by_name = collections.defaultdict(list)
            for i in items:
                by_name[i["name"]].append(i)
            dup_groups = {k: v for k, v in by_name.items() if len(v) > 1}
            for name, group in sorted(dup_groups.items()):
                keys = [(i.get("brewery") or "", i.get("prefecture")
                         or i.get("region") or "") for i in group]
                for key, count in collections.Counter(keys).items():
                    if count > 1:
                        dup_ids = [i["id"] for i in group
                                   if (i.get("brewery") or "",
                                       i.get("prefecture")
                                       or i.get("region") or "") == key]
                        errors.append(
                            f"{entry['path']}: duplicate sake brand "
                            f"{name!r} brewery={key[0]!r} "
                            f"prefecture={key[1]!r} x{count}: {dup_ids}")
            if dup_groups:
                print(f"sake: same-name brand groups {len(dup_groups)} "
                      f"({sum(len(v) for v in dup_groups.values())} items, "
                      f"distinct brewery/prefecture; search must show "
                      f"brewery and prefecture)")
        for item in items:
            if not item.get("name"):
                errors.append(f"{entry['path']}: item without name: {item.get('id')}")
                break
            if not item["id"].startswith(entry["genre"] + ":"):
                errors.append(f"{entry['path']}: bad id format: {item['id']}")
                break
        print(f"{entry['genre']}: {len(items)} items, {len(data)} bytes, gzip目安はREADME参照")
        totals = {"products": 0, "specs": 0, "description": 0, "image": 0, "with_id": 0}
        seen_product_ids = set()
        if entry["genre"] == "sake":
            sake_items = items
        for item in items:
            for k, v in check_products(item.get("products"),
                                       f"{entry['path']}:{item.get('id')}", errors,
                                       brand_id=item.get("id"),
                                       seen_ids=seen_product_ids).items():
                totals[k] = totals.get(k, 0) + v
        if totals["products"]:
            print(f"  products: {totals['products']} (id {totals['with_id']}, "
                  f"specs {totals['specs']}, description {totals['description']}, "
                  f"image {totals['image']})")
    # overlay正本も同じ商品IFで検証し、data/sake.json との一致を確認する
    # (ローカル控えは overlay/、GitHub リポジトリ内は data/overlay/)
    overlay_path = next((p for p in (ROOT / "overlay" / "sake-overlay.json",
                                     ROOT / "data" / "overlay" / "sake-overlay.json")
                         if p.exists()), None)
    if overlay_path is not None:
        overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
        totals = {"products": 0, "specs": 0, "description": 0, "image": 0, "with_id": 0}
        seen_product_ids = set()
        sake_by_id = {i["id"]: i for i in sake_items} if sake_items else {}
        for e in overlay.get("entries", []):
            brand_id = e.get("brandId")
            for k, v in check_products(e.get("products"),
                                       f"overlay:{brand_id}", errors,
                                       brand_id=brand_id,
                                       seen_ids=seen_product_ids).items():
                totals[k] = totals.get(k, 0) + v
            seqs = [int(PRODUCT_ID_RE.match(p["id"]).group(2))
                    for p in e.get("products") or []
                    if isinstance(p.get("id"), str) and PRODUCT_ID_RE.match(p["id"])]
            next_seq = e.get("nextProductSeq")
            if not isinstance(next_seq, int) or next_seq <= max(seqs, default=0):
                errors.append(f"overlay:{brand_id}: nextProductSeq {next_seq!r} "
                              f"must be > max product seq {max(seqs, default=0)}")
            item = sake_by_id.get(brand_id)
            if item is None:
                errors.append(f"overlay:{brand_id}: brand not in data/sake.json")
            else:
                for field in MERGE_FIELDS:
                    if item.get(field) != e.get(field):
                        errors.append(f"overlay:{brand_id}: {field} differs from "
                                      f"data/sake.json (run scripts/apply_overlay.py)")
        print(f"overlay: {len(overlay.get('entries', []))} entries, "
              f"products {totals['products']} (id {totals['with_id']}, "
              f"specs {totals['specs']}, description {totals['description']}, "
              f"image {totals['image']})")
    # whisky overlay の一致確認
    w_overlay_path = next((p for p in (ROOT / "overlay" / "whisky-overlay.json",
                                       ROOT / "data" / "overlay" / "whisky-overlay.json")
                           if p.exists()), None)
    if w_overlay_path is not None:
        import copy as _copy
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from apply_overlay import merge_overlay_into_whisky
        w_overlay = json.loads(w_overlay_path.read_text(encoding="utf-8"))
        whisky_doc = json.loads((ROOT / "data" / "whisky.json").read_text(encoding="utf-8"))
        expected = _copy.deepcopy(whisky_doc)
        w_stats = merge_overlay_into_whisky(expected, w_overlay)
        if expected != whisky_doc:
            errors.append("whisky overlay differs from data/whisky.json "
                          "(run scripts/apply_overlay.py)")
        # 重複除外: 除外IDが items に無く、代表IDが残っていること。
        # idAliases は配布しない（未公開のためアプリ側寄せ対応は不要）
        exclusions = w_overlay.get("duplicateExclusions", [])
        excluded_ids = {e["excludedId"] for e in exclusions}
        canonical_ids = {e["canonicalId"] for e in exclusions}
        if "idAliases" in whisky_doc:
            errors.append("whisky: idAliases must not be distributed")
        whisky_ids = {i["id"] for i in whisky_doc["items"]}
        leaked = excluded_ids & whisky_ids
        if leaked:
            errors.append(f"whisky duplicate-excluded ids still in items: {sorted(leaked)}")
        missing_canonical = canonical_ids - whisky_ids
        if missing_canonical:
            errors.append(f"whisky canonical ids missing: {sorted(missing_canonical)}")
        jp_items = [i for i in whisky_doc["items"] if i.get("country") == "JP"]
        jp_without = [i["id"] for i in jp_items if not i.get("nameJa")]
        if jp_without:
            errors.append(f"whisky JP items without nameJa: {jp_without}")
        print(f"whisky overlay: distilleries {len(w_overlay.get('distilleryEntries', []))}, "
              f"brands {len(w_overlay.get('brandEntries', []))}, "
              f"brandNameJa {w_stats['with_brand_name_ja']}/{len(whisky_doc['items'])}, "
              f"nameJa {w_stats['with_name_ja']}")
    # wine overlay正本と data/wine.json の japaneseNames の一致
    wine_overlay_path = next((p for p in (ROOT / "overlay" / "wine-overlay.json",
                                          ROOT / "data" / "overlay" / "wine-overlay.json")
                              if p.exists()), None)
    if wine_overlay_path is not None:
        wine_overlay = json.loads(wine_overlay_path.read_text(encoding="utf-8"))
        wine_doc = json.loads((ROOT / "data" / "wine.json").read_text(encoding="utf-8"))
        dict_names = ("regions", "subRegions", "producers", "varieties",
                      "colors", "classifications", "styles", "countries")
        expected = {name: wine_overlay.get(name, {}) for name in dict_names}
        if wine_doc.get("japaneseNames") != expected:
            errors.append("wine: japaneseNames differs from overlay/wine-overlay.json "
                          "(run scripts/apply_overlay.py)")
        print("wine overlay: " + ", ".join(
            f"{name} {len(expected[name])}" for name in dict_names))
    # 既存ID削除チェック: 前版にあったIDが消えていないか
    if args.previous_dir:
        previous_ids, previous_product_ids = load_previous_ids(args.previous_dir)
        approved = approved_excluded_ids()
        for genre, prev in sorted(previous_ids.items()):
            removed = prev - current_ids.get(genre, set()) - approved
            if removed:
                errors.append(
                    f"{genre}: existing ids removed without approval "
                    f"({len(removed)}): {sorted(removed)[:20]}")
            else:
                allowed = (prev - current_ids.get(genre, set())) & approved
                print(f"{genre}: id deletion check OK "
                      f"(previous {len(prev)}, approved exclusions "
                      f"{len(allowed)})")
        removed_products = (previous_product_ids - current_product_ids
                            - approved)
        if removed_products:
            errors.append(
                f"sake products: existing product ids removed "
                f"without approval ({len(removed_products)}): "
                f"{sorted(removed_products)[:20]}")
        else:
            allowed_products = ((previous_product_ids
                                 - current_product_ids) & approved)
            print(f"sake products: id deletion check OK "
                  f"(previous {len(previous_product_ids)}, approved "
                  f"exclusions {len(allowed_products)})")
    else:
        print("注意: 既存ID削除チェック未実施。"
              "データアップ時は --previous-dir <前版> 必須")
    if errors:
        print("NG:", *errors, sep="\n  ")
        return 1
    print("OK: all files valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
