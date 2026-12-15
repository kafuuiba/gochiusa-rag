"""检索 + 生成。

用法：
    python rag.py "智乃的性格真的那么内向吗"
    python rag.py                    # 进交互模式
    python rag.py -k 8 "心爱是哪国人"
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np

from common import AppError, DATA, die, env, load_env, post_json
from embed import embed_one

DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
TOP_K = 5

PROMPT = """你是《请问您今天要来点兔子吗？》的考据助手。请严格遵守：

1. 只依据下面给出的资料回答，不要用你自己已有知识补充情节、人物关系或设定。
2. 资料不足以回答时，直接说「现有资料里没有提到这一点」，再说明资料覆盖了哪些相关内容，不要猜。
3. 每个结论后面用 [编号] 标注依据，可以标多个。
4. 资料之间说法冲突时，把两种说法都列出来，各自标注编号。
5. 简体中文，简洁，不要大段复述资料原文。
6. 若上方有多轮历史对话：它只用于理解「她 / 那个 / 那里」等指代；结论仍只能来自本轮资料，历史回答不能当依据，也不要沿用历史回答里的 [编号]。

资料：
{ctx}

问题：{q}"""


def load_index():
    meta_p, vec_p, ch_p = DATA / "meta.json", DATA / "vectors.npy", DATA / "chunks.jsonl"
    for p in (meta_p, vec_p, ch_p):
        if not p.exists():
            die(f"缺少 {p.name}，先跑 build_index.py")
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    items = [json.loads(l) for l in ch_p.read_text(encoding="utf-8").splitlines() if l.strip()]
    vecs = np.load(vec_p)
    if len(items) != vecs.shape[0]:
        die(f"块数 {len(items)} 与向量行数 {vecs.shape[0]} 不一致，重建索引")
    now = env("EMBED_MODEL", "BAAI/bge-m3")
    if meta.get("model") and meta["model"] != now:
        die(f"建库用的是 {meta['model']}，当前配置是 {now}，两者必须一致，否则坐标系不同")
    return meta, items, vecs


def search(q, items, vecs, k=TOP_K):
    qv = embed_one(q)
    if qv.shape[0] != vecs.shape[1]:
        die(f"问题向量 {qv.shape[0]} 维，库是 {vecs.shape[1]} 维，模型不匹配")
    scores = vecs @ qv                      # 都已归一化，点积即余弦
    top = np.argsort(-scores)[:k]
    return [(int(i), float(scores[i])) for i in top]


def build_ctx(hits, items):
    parts = []
    for n, (i, _) in enumerate(hits, 1):
        it = items[i]
        parts.append(f"[{n}]（{it['source']} · {it['section']}）\n{it['text']}")
    return "\n\n".join(parts)


def generate(q, hits, items, history=None):
    load_env()
    # 生成端可以指向任何 OpenAI 兼容服务：DeepSeek 官方、或硅基流动上的模型
    key = env("CHAT_API_KEY") or env("DEEPSEEK_API_KEY") or env("SILICONFLOW_API_KEY")
    if not key:
        die("没找到生成用的 key，在 .env 里配 CHAT_API_KEY 或 DEEPSEEK_API_KEY")
    base = env("CHAT_BASE", DEFAULT_BASE).rstrip("/")
    model = env("CHAT_MODEL", DEFAULT_MODEL)
    # 多轮对话：把前几轮问答按 OpenAI 格式放进 messages，最后一条 user 是本轮带资料的 prompt。
    # 历史只给「指代」提供上下文，资料仍由本轮检索决定（PROMPT 第 6 条约束）。
    msgs = []
    for h in (history or []):
        msgs.append({"role": "user", "content": h["q"]})
        msgs.append({"role": "assistant", "content": h["a"]})
    msgs.append({"role": "user", "content": PROMPT.format(ctx=build_ctx(hits, items), q=q)})
    payload = {
        "model": model,
        "messages": msgs,
        "temperature": 0.2,
    }
    try:
        data = post_json(base + "/chat/completions", payload,
                         {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    except RuntimeError as e:
        msg = str(e)
        if "402" in msg or "insufficient" in msg.lower():
            die("账户余额不足，生成端也需要额度")
        if "404" in msg or "model" in msg.lower() and "not" in msg.lower():
            die(f"模型 {model} 在当前服务上不可用，检查 .env 里的 CHAT_MODEL")
        raise
    return data["choices"][0]["message"]["content"].strip()


def ask(q, items, vecs, k=TOP_K, show=False):
    hits = search(q, items, vecs, k)
    print("\n答案")
    print(generate(q, hits, items))
    print("\n依据")
    for n, (i, s) in enumerate(hits, 1):
        it = items[i]
        print(f"  [{n}] {s:.3f}  {it['source']} · {it['section']}")
        if show:
            print("      " + it["text"].replace("\n", "\n      ")[:400])
        else:
            print("      " + it["text"].replace("\n", " ")[:90] + "…")


def main():
    args = sys.argv[1:]
    k, show = TOP_K, False
    if "-k" in args:
        i = args.index("-k")
        k = int(args[i + 1])
        del args[i:i + 2]
    if "--show" in args:
        show = True
        args.remove("--show")

    load_env()
    meta, items, vecs = load_index()
    print(f"索引就绪：{meta['count']} 块 × {meta['dim']} 维（{meta['model']}，建于 {meta['built_at']}）")

    if args:
        ask(" ".join(args), items, vecs, k, show)
        return
    print("输入问题，空行退出。")
    while True:
        try:
            q = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q:
            break
        ask(q, items, vecs, k, show)


if __name__ == "__main__":
    try:
        main()
    except AppError as e:
        print(f"[错误] {e}", file=sys.stderr)
        sys.exit(1)
