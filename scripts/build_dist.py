#!/usr/bin/env python3
"""Cloudflare Pages 配信用 dist/ を組み立てる。

決定 (2026-12-23 つぐ): 配信は Cloudflare Pages + gzip。
Cloudflare Pages は 1ファイル 25MiB 上限のため、生 wine.json (約45MB) は
そのまま置けない。全ジャンルを .json.gz で配り、アプリ側で展開する。

入力:  manifest.json (dataVersion / generatedAt / files の正本), data/*.json, licenses/*.md
出力:  dist/manifest.json
       dist/data/<dataVersion>/<genre>.json.gz   (バージョン付きパス = immutable キャッシュ可)
       dist/licenses/*.md
       dist/_headers, dist/index.html, dist/privacy-policy/index.html, dist/support/index.html

dist/manifest.json の files[] 項目:
  genre, path, encoding="gzip",
  sha256            … .json.gz ファイル本体の SHA-256 (ダウンロード検証用)
  contentSha256     … 展開後 JSON の SHA-256 (展開後検証用)
  sizeBytes         … .json.gz のサイズ
  uncompressedSizeBytes … 展開後 JSON のサイズ
  itemCount, updatedAt

アプリ側手順: manifest 確認 -> sha256 が変わったジャンルだけ取得 ->
.gz の sha256/sizeBytes 検証 -> gzip 展開 -> contentSha256/itemCount 検証 ->
全て通ったジャンルだけ原子的に差し替え。失敗時は旧版維持、エラー表示なし。

Cloudflare Pages のビルド設定:
  Build command:        python3 scripts/build_dist.py
  Build output directory: dist
"""
import gzip
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
MAX_ASSET_BYTES = 25 * 1024 * 1024  # Cloudflare Pages 1ファイル上限 25MiB

HEADERS = """\
/manifest.json
  Cache-Control: public, max-age=300, must-revalidate
/data/*
  Cache-Control: public, max-age=31536000, immutable
"""

INDEX_HTML = """\
<!DOCTYPE html>
<html lang="ja">
<head><meta charset="utf-8"><title>Nomistory 銘柄データ</title></head>
<body>
<h1>Nomistory 銘柄データ</h1>
<p>Nomistory アプリ用の銘柄辞書データ配信ページです。</p>
<ul>
  <li><a href="/manifest.json">manifest.json</a></li>
  <li><a href="/licenses/sakenowa.md">さけのわ 帰属表示</a></li>
  <li><a href="/licenses/lwin.md">LWIN 帰属表示</a></li>
  <li><a href="/licenses/uisge-beatha.md">Uisge Beatha 帰属表示</a></li>
</ul>
</body>
</html>
"""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    source = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    version = source["dataVersion"]

    if DIST.exists():
        shutil.rmtree(DIST)
    (DIST / "data" / version).mkdir(parents=True)
    (DIST / "licenses").mkdir(parents=True)

    files = []
    for entry in source["files"]:
        raw = (ROOT / entry["path"]).read_bytes()
        if sha256_hex(raw) != entry["sha256"]:
            print(f"ERROR: {entry['path']} の sha256 が manifest.json と一致しない", file=sys.stderr)
            return 1
        gz = gzip.compress(raw, compresslevel=9, mtime=0)
        if len(gz) >= MAX_ASSET_BYTES:
            print(f"ERROR: {entry['genre']}.json.gz が 25MiB 上限を超える ({len(gz)} bytes)", file=sys.stderr)
            return 1
        rel = f"data/{version}/{entry['genre']}.json.gz"
        (DIST / rel).write_bytes(gz)
        files.append({
            "genre": entry["genre"],
            "path": rel,
            "encoding": "gzip",
            "sha256": sha256_hex(gz),
            "contentSha256": entry["sha256"],
            "sizeBytes": len(gz),
            "uncompressedSizeBytes": len(raw),
            "itemCount": entry["itemCount"],
            "updatedAt": entry["updatedAt"],
        })
        print(f"{rel}: {len(raw)} -> {len(gz)} bytes, {entry['itemCount']} items")

    for lic in sorted((ROOT / "licenses").glob("*.md")):
        shutil.copyfile(lic, DIST / "licenses" / lic.name)

    manifest = {
        "schemaVersion": source["schemaVersion"],
        "dataVersion": version,
        "generatedAt": source["generatedAt"],
        "minAppVersion": source["minAppVersion"],
        "files": files,
    }
    (DIST / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for page in ("privacy-policy", "support"):
        src = ROOT / page / "index.html"
        if src.exists():
            (DIST / page).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, DIST / page / "index.html")
            print(f"{page}/index.html")
    (DIST / "_headers").write_text(HEADERS, encoding="utf-8")
    (DIST / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    print(f"dist/manifest.json: dataVersion={version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
