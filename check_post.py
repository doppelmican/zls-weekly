"""X 投稿文の文字数を X と同じ数え方で確かめる。

日本語など全角は 1 文字 = 2、半角は 1、URL は長さに関係なく 23 として数える。
上限は 280。
文字数が上限内なら、X の投稿画面を文面入りで開くリンク（Web Intent）も表示する。

使い方:
    python check_post.py output/post-2026-11-20.txt
"""

from __future__ import annotations

import re
import sys
import urllib.parse
from pathlib import Path

LIMIT = 280
URL = re.compile(r"https?://\S+")


def weight(text: str) -> int:
    urls = URL.findall(text)
    rest = URL.sub("", text)
    # X の数え方: U+0000–U+10FF と一部の記号は 1、それ以外（日本語など）は 2
    return sum(1 if ord(c) <= 0x10FF or 0x2000 <= ord(c) <= 0x200D or 0x2010 <= ord(c) <= 0x201F
               or 0x2032 <= ord(c) <= 0x2037 else 2 for c in rest) + 23 * len(urls)


def intent_link(text: str) -> str:
    """押すと X の投稿画面が文面入りで開くリンク。投稿はされない（ポストを押すのは本人）。"""
    return "https://x.com/intent/post?text=" + urllib.parse.quote(text, safe="")


def main() -> int:
    if len(sys.argv) != 2:
        print("使い方: python check_post.py <投稿文ファイル>")
        return 2
    text = Path(sys.argv[1]).read_text(encoding="utf-8").strip()
    w = weight(text)
    ok = w <= LIMIT
    print(f"{'OK' if ok else 'OVER'}: {w} / {LIMIT}")
    if ok:
        print("LINK: " + intent_link(text))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
