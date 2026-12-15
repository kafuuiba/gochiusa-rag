"""把正文块切成检索单元。

切法：先按标题把正文分节，再在每节内按段落打包到目标字数，
跨块时把上一块的末尾段落带过去一小段，避免答案被切断在边界上。
每个块记下「词条名 + 章节路径」，向量化时一起编码，引用时只显示正文。
"""
import json
import re
from collections import Counter
from pathlib import Path

from common import DATA, parse_stem

TARGET = 420       # 每块目标字数
MAX_PARA = 800     # 单段超过这个长度就按句号硬切
CARRY = 1          # 跨块时带过去的段落数，0 表示不重叠

SENT = re.compile(r"(?<=[。！？；!?;\n])")


def split_long(text, limit=MAX_PARA):
    if len(text) <= limit:
        return [text]
    sents, cur = [], ""
    for s in SENT.split(text):
        if not s:
            continue
        if len(cur) + len(s) > limit and cur:
            sents.append(cur)
            cur = s
        else:
            cur += s
    if cur:
        sents.append(cur)
    return sents


def sections_of(blocks):
    """按标题层级切节，返回 [(path, [段落...])]"""
    out = []
    stack = {}          # level -> 标题文字
    cur_path, cur_paras = [], []
    for b in blocks:
        if b["kind"] == "h":
            if cur_paras:
                out.append((cur_path, cur_paras))
                cur_paras = []
            lvl = b["level"]
            stack[lvl] = b["text"].strip()
            for k in list(stack):
                if k > lvl:
                    del stack[k]
            cur_path = [stack[k] for k in sorted(stack)]
        else:
            cur_paras.extend(split_long(b["text"]))
    if cur_paras:
        out.append((cur_path, cur_paras))
    return out


def pack(paras, target=TARGET, carry=CARRY):
    chunks, cur = [], []
    for p in paras:
        if cur and sum(len(x) for x in cur) + len(p) > target:
            chunks.append(cur)
            cur = cur[-carry:] if carry and len(cur) > carry else []
        cur.append(p)
    if cur:
        chunks.append(cur)
    return ["\n".join(c) for c in chunks]


def build(target=TARGET):
    items, idx = [], 0
    files = sorted(DATA.glob("*.blocks.jsonl"))
    if not files:
        print("data/ 里没有 *.blocks.jsonl，先跑 extract.py")
        return []

    # 「请问您今天要来点兔子吗？」同时是主条目、章节列表、音乐列表的词条名，
    # 重名时把定位拼进 source，否则引用里三份资料长得一模一样，没法核对。
    parsed = [(f,) + parse_stem(f.name[: -len(".blocks.jsonl")]) for f in files]
    dup = Counter(name for _, name, _ in parsed)

    for f, source, role in parsed:
        if dup[source] > 1 and role:
            source = f"{source}（{role}）"
        blocks = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
        for path, paras in sections_of(blocks):
            sec = " · ".join(path) if path else "正文"
            for text in pack(paras, target):
                if len(text) < 40:
                    continue
                idx += 1
                items.append({
                    "id": idx,
                    "source": source,
                    "role": role,
                    "section": sec,
                    "text": text,
                    "embed_text": f"{source} · {sec}\n{text}",
                })
    out = DATA / "chunks.jsonl"
    with out.open("w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(it, ensure_ascii=False) + "\n")
    total = sum(len(i["text"]) for i in items)
    print(f"切出 {len(items)} 块，共 {total} 字，平均 {total // max(len(items),1)} 字/块 -> {out.name}")
    return items


if __name__ == "__main__":
    build()
