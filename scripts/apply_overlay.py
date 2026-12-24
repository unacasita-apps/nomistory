#!/usr/bin/env python3
"""自前上乗せ辞書 (overlay) を data/sake.json へマージする。

正本は overlay/sake-overlay.json (GitHub リポジトリ内では
data/overlay/sake-overlay.json)。data/sake.json の readingKana / aliases /
description / products は overlay からの生成物であり、手で編集しない。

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
SAKE_PATH = ROOT / "data" / "sake.json"
MANIFEST_PATH = ROOT / "manifest.json"
# overlay から data/sake.json へ写す項目。これ以外 (brandName / brewery /
# source / verifiedAt / nextProductSeq 等) は正本側だけの管理情報。
MERGE_FIELDS = ("readingKana", "aliases", "description", "products")
ID_RE = re.compile(r"^(sake:[^:]+):product:([1-9][0-9]*)$")


def find_overlay_path() -> Path:
    for path in OVERLAY_CANDIDATES:
        if path.exists():
            return path
    raise SystemExit(f"overlay が見つかりません: {[str(p) for p in OVERLAY_CANDIDATES]}")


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


def update_manifest(data_version: str, sake_bytes: bytes, item_count: int) -> None:
    manifest = load_json(MANIFEST_PATH)
    now = datetime.now(timezone.utc)
    manifest["dataVersion"] = data_version
    manifest["generatedAt"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for entry in manifest["files"]:
        if entry["genre"] == "sake":
            entry["sha256"] = hashlib.sha256(sake_bytes).hexdigest()
            entry["sizeBytes"] = len(sake_bytes)
            entry["itemCount"] = item_count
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

    total_products = stats["products"]
    print(f"overlay: {stats['entries']} entries, products {total_products}, "
          f"新規採番 {assigned} 件")
    if args.check:
        if overlay_changed or sake_changed:
            print("NG: 採番またはマージが未反映 (apply_overlay.py を実行すること)")
            return 1
        print("OK: overlay と data/sake.json は一致")
        return 0

    if overlay_changed:
        dump_overlay(overlay_path, overlay)
        print(f"{overlay_path.relative_to(ROOT)}: 更新")
    if sake_changed:
        SAKE_PATH.write_bytes(sake_bytes)
        print(f"data/sake.json: 更新 ({len(sake_bytes)} bytes)")
    if not overlay_changed and not sake_changed:
        print("変更なし")
    if args.data_version:
        update_manifest(args.data_version, sake_bytes, len(doc["items"]))
        print(f"manifest.json: dataVersion={args.data_version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
