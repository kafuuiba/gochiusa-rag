"""调用 embedding 接口，把文本变成向量。

接口按 OpenAI 兼容格式写的，所以换模型/换供应商只改 .env。
返回的矩阵已经做过 L2 归一化，之后余弦相似度直接点积即可。
"""
import sys

import numpy as np

from common import AppError, die, env, load_env, post_json

DEFAULT_BASE = "https://api.siliconflow.cn/v1"
DEFAULT_MODEL = "BAAI/bge-m3"


def _normalize(m):
    norm = np.linalg.norm(m, axis=1, keepdims=True)
    norm[norm == 0] = 1.0
    return m / norm


def embed_texts(texts, batch=24, verbose=True):
    load_env()
    key = env("SILICONFLOW_API_KEY")
    if not key:
        die("没找到 SILICONFLOW_API_KEY，检查项目根目录的 .env")
    base = env("EMBED_BASE", DEFAULT_BASE).rstrip("/")
    model = env("EMBED_MODEL", DEFAULT_MODEL)
    url = base + "/embeddings"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    out = []
    for i in range(0, len(texts), batch):
        part = texts[i:i + batch]
        try:
            data = post_json(url, {"model": model, "input": part, "encoding_format": "float"}, headers)
        except RuntimeError as e:
            msg = str(e)
            if "402" in msg or "insufficient" in msg.lower():
                die("账户余额不足。硅基流动需先充值（1 元足够跑完这个项目）或完成实名认证领取赠送额度")
            if "401" in msg or "invalid" in msg.lower() or "unauthorized" in msg.lower():
                die("API key 无效或已失效，去控制台重新复制一个")
            if "model" in msg.lower() and "not" in msg.lower():
                die(f"模型 {model} 不可用，检查 .env 里的 EMBED_MODEL 写法")
            raise
        rows = sorted(data["data"], key=lambda d: d["index"])
        out.extend(r["embedding"] for r in rows)
        if verbose:
            print(f"  已编码 {min(i + batch, len(texts))}/{len(texts)}", flush=True)

    m = np.asarray(out, dtype=np.float32)
    if m.ndim != 2:
        die(f"接口返回维度异常：{m.shape}")
    return _normalize(m)


def embed_one(text):
    return embed_texts([text], verbose=False)[0]


if __name__ == "__main__":
    try:
        s = sys.argv[1] if len(sys.argv) > 1 else "智乃性格内向，见陌生人会躲"
        v = embed_one(s)
        print(f"维度 {v.shape[0]} | 前 6 个值 {np.round(v[:6], 4).tolist()} | L2 长度 {np.linalg.norm(v):.4f}")
    except AppError as e:
        print(f"[错误] {e}", file=sys.stderr)
        sys.exit(1)
