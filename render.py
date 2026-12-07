"""output/digest-*.json から、ログイン不要で見られるページを作る。

- issue.html : 記事ページ（zls-weekly.html にデータを埋め込む）
- index.html : トップのメニュー画面（menu-template.html にデータを埋め込む）

使い方:
    python render.py
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "zls-weekly.html"
OUT = HERE / "issue.html"
MENU_TEMPLATE = HERE / "menu-template.html"
MENU_OUT = HERE / "index.html"
GOODS_TEMPLATE = HERE / "goods-template.html"
GOODS_OUT = HERE / "goods.html"
GOODS_STATUS = HERE / "goods-status.js"

CONFIG = HERE / "config.json"
SITE_NAME = "週刊ゾンサガ通信"
DEFAULT_DESC = "ゾンビランドサガのグッズ（販売期間・オンライン販売・事後通販）とニュースを毎週まとめる、ファンによる非公式ページ。"


def head(latest: dict | None, path: str = "") -> str:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
    site = (cfg.get("site_url") or "").rstrip("/")
    desc = (latest or {}).get("headline") or DEFAULT_DESC
    e = html.escape
    meta = [
        f'<meta name="description" content="{e(desc)}">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:site_name" content="{SITE_NAME}">',
        f'<meta property="og:title" content="{SITE_NAME}（非公式）">',
        f'<meta property="og:description" content="{e(desc)}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    # X のカード画像は絶対 URL が必要なので、公開先が決まっている時だけ入れる
    if site:
        meta += [
            f'<meta property="og:url" content="{e(site)}/{e(path)}">',
            f'<meta property="og:image" content="{e(site)}/og.png">',
            f'<meta name="twitter:image" content="{e(site)}/og.png">',
        ]
    return (
        '<!doctype html><html lang="ja"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        + "".join(meta)
        + "<style>:root{color-scheme:light;padding-top:env(safe-area-inset-top,0px);"
        "padding-bottom:env(safe-area-inset-bottom,0px)}body{margin:0}"
        "img{max-width:100%}[hidden]{display:none!important}</style></head><body>"
    )


def render_static(src_name: str, tpl_name: str, out_name: str, var: str, headline: str) -> None:
    """features/ の JSON をテンプレートに埋め込んで、固定ページを書き出す。"""
    src = HERE / "features" / src_name
    tpl = HERE / tpl_name
    if not (src.exists() and tpl.exists()):
        return
    data = json.dumps(json.loads(src.read_text(encoding="utf-8")), ensure_ascii=False).replace("</", "<\\/")
    page = tpl.read_text(encoding="utf-8")
    idx = page.rfind("<script>")
    page = page[:idx] + f"<script>window.{var} = {data};</script>\n" + page[idx:]
    (HERE / out_name).write_text(head({"headline": headline}) + page + "</body></html>", encoding="utf-8")
    print(f"{out_name} を書き出しました")


def render_guide() -> None:
    render_static("firsttime.json", "guide-template.html", "guide.html", "__GUIDE__",
                  "はじめて佐賀に行く人のための、ゾンビランドサガ聖地巡礼モデルコース（非公式）")


def render_access() -> None:
    """features/access.json から移動ガイド（access.html）を作る。"""
    src = HERE / "features" / "access.json"
    tpl = HERE / "access-template.html"
    if not (src.exists() and tpl.exists()):
        return
    data = json.dumps(json.loads(src.read_text(encoding="utf-8")), ensure_ascii=False).replace("</", "<\\/")
    page = tpl.read_text(encoding="utf-8")
    idx = page.rfind("<script>")
    page = page[:idx] + f"<script>window.__ACCESS__ = {data};</script>\n" + page[idx:]
    guide = {"headline": "佐賀空港と主な駅で借りられるレンタカー・レンタサイクル・シェアサイクルのまとめ（非公式）"}
    (HERE / "access.html").write_text(head(guide) + page + "</body></html>", encoding="utf-8")
    print("access.html（移動ガイド）を書き出しました")


def main() -> int:
    digests = []
    for p in sorted((HERE / "output").glob("digest-*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"[warn] 読み込めません {p.name}: {e}", file=sys.stderr)
            continue
        d["id"] = p.stem.removeprefix("digest-")
        post_path = HERE / "output" / f"post-{d['id']}.txt"
        if post_path.is_file():
            d["xPost"] = post_path.read_text(encoding="utf-8-sig").strip()
        digests.append(d)

    data = json.dumps(digests, ensure_ascii=False).replace("</", "<\\/")
    page = TEMPLATE.read_text(encoding="utf-8")
    goods_status = GOODS_STATUS.read_text(encoding="utf-8")
    inject = f"<script>window.__DIGESTS__ = {data};\n{goods_status}</script>\n"
    # 表示処理の <script> より前にデータを置く
    idx = page.rfind("<script>")
    page = page[:idx] + inject + page[idx:]

    latest = max(digests, key=lambda d: str(d.get("rangeTo", "")), default=None)
    OUT.write_text(head(latest, "issue.html") + page + "</body></html>", encoding="utf-8")
    if MENU_TEMPLATE.exists():
        menu = MENU_TEMPLATE.read_text(encoding="utf-8")
        idx = menu.rfind("<script>")
        menu = menu[:idx] + inject + menu[idx:]
        MENU_OUT.write_text(head(latest) + menu + "</body></html>", encoding="utf-8")
        print("index.html（メニュー画面）を書き出しました")
    goods_data = json.dumps([
        {"id": issue["id"], "goods": issue.get("goods") or []} for issue in digests
    ], ensure_ascii=False).replace("</", "<\\/")
    goods_page = GOODS_TEMPLATE.read_text(encoding="utf-8")
    idx = goods_page.rfind("<script>")
    goods_inject = f"<script>window.__GOODS_ISSUES__ = {goods_data};\n{goods_status}</script>\n"
    goods_page = goods_page[:idx] + goods_inject + goods_page[idx:]
    goods_head = head({"headline": "ゾンサガグッズの販売・受付状況と終了履歴"}, "goods.html")
    GOODS_OUT.write_text(goods_head + goods_page + "</body></html>", encoding="utf-8")
    print("goods.html（グッズ販売・受付状況）を書き出しました")
    render_access()
    render_guide()
    print(f"{len(digests)} 号を issue.html に書き出しました")
    return 0


if __name__ == "__main__":
    sys.exit(main())
