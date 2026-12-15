"""一条命令建库：raw/*.html -> 正文 -> 切块 -> 向量 -> data/vectors.npy"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np

from chunk import build as build_chunks
from common import AppError, DATA, RAW, env, load_env, parse_stem
from embed import embed_texts
from extract import clean_blocks, parse_html


def html_to_blocks():
    files = sorted(RAW.glob("*.html")) + sorted(RAW.glob("*.htm"))
    if not files:
        print("raw/ 是空的。先把词条页面存成 HTML 放进去。")
        return 0
    total = 0
    for f in files:
        blocks = clean_blocks(parse_html(f.read_text(encoding="utf-8", errors="ignore")))
        chars = sum(len(b["text"]) for b in blocks)
        total += chars
        name, role = parse_stem(f.stem)
        # 文件名保留原始后缀，切块时再解析出「定位」，否则这一步信息就丢了
        out = DATA / (f.stem + ".blocks.jsonl")
        with out.open("w", encoding="utf-8") as fh:
            for b in blocks:
                fh.write(json.dumps(b, ensure_ascii=False) + "\n")
        tag = f"（{role}）" if role else ""
        print(f"  {f.name} -> {name}{tag}：{chars} 字")
    return total


def main():
    load_env()
    t0 = time.time()
    print("[1/3] 提取正文")
    chars = html_to_blocks()
    if not chars:
        return

    print("[2/3] 切块")
    items = build_chunks()
    if not items:
        return

    print(f"[3/3] 向量化（模型 {env('EMBED_MODEL', 'BAAI/bge-m3')}）")
    vecs = embed_texts([it["embed_text"] for it in items])

    np.save(DATA / "vectors.npy", vecs)
    meta = {
        "model": env("EMBED_MODEL", "BAAI/bge-m3"),
        "dim": int(vecs.shape[1]),
        "count": int(vecs.shape[0]),
        "chars": chars,
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (DATA / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n完成：{meta['count']} 块 × {meta['dim']} 维，用时 {time.time() - t0:.1f}s")
    print(f"文件：{(DATA / 'vectors.npy')}")


if __name__ == "__main__":
    try:
        main()
    except AppError as e:
        print(f"[错误] {e}", file=sys.stderr)
        sys.exit(1)
