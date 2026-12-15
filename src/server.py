"""把检索问答包成 HTTP 服务。

用法：
    python src/server.py                 # 默认 http://127.0.0.1:8000
    python src/server.py --port 9000
    PORT=8080 python src/server.py

接口：
    GET  /              前端单页
    POST /api/chat      {"question": "...", "k": 5} -> {"answer", "sources", "elapsed"}
    GET  /api/health    {"ok", "count", "dim", "model", "built_at"}
    GET  /api/gate      {"required"} 告诉前端要不要弹口令框
    POST /api/unlock    {"code": "..."} -> {"ok"}，失败 401，试错过多 429

口令：.env 里 ACCESS_CODE=xxx 即开启，留空则完全不校验（本地调试用）。
开启后 /api/chat 必须带 X-Access-Code 头，否则 401。
这一层挡的是「拿到链接的陌生人顺手提问、烧掉 key 额度」，不是账号体系——口令只有一条。

为什么不用 FastAPI：这台机器装不上包，而标准库够用。索引只在启动时读一次，
789 块 × 1024 维常驻内存约 3 MB，检索是一次矩阵乘，不需要框架。
真要上生产，换 FastAPI + gunicorn 只影响本文件，检索和生成逻辑不用动。
"""
import argparse
import hmac
import json
import os
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common import AppError, ROOT, load_env  # noqa: E402
from rag import TOP_K, generate, load_index, search  # noqa: E402

WEB = ROOT / "web"
MAX_BODY = 32 * 1024
MAX_Q = 300
MAX_HISTORY = 3        # 只带最近 3 轮，防止 token 越滚越大

# 口令校验：code 为空表示不设防（本地调试）
ACCESS = {"code": "", "fails": {}}
UNLOCK_MAX = 8        # 同一 IP 在窗口内最多试错 8 次
UNLOCK_WINDOW = 600   # 窗口 10 分钟

STATE = {"meta": None, "items": None, "vecs": None}


def init_index():
    meta, items, vecs = load_index()
    STATE.update(meta=meta, items=items, vecs=vecs)
    print(f"索引已载入：{meta['count']} 块 × {meta['dim']} 维（{meta['model']}，建于 {meta['built_at']}）")


def excerpt(text, limit=260):
    t = " ".join(text.split())
    return t if len(t) <= limit else t[:limit] + "…"


def clean_history(raw):
    """只收结构合法的最近几轮 {q, a}，长度截断；非法条目忽略。"""
    out = []
    if not isinstance(raw, list):
        return out
    for h in raw[-MAX_HISTORY:]:
        if not isinstance(h, dict):
            continue
        q, a = h.get("q"), h.get("a")
        if not (isinstance(q, str) and isinstance(a, str)):
            continue
        q, a = q.strip(), a.strip()
        if q and a:
            out.append({"q": q[:MAX_Q], "a": a[:800]})
    return out


def search_query(question, history):
    """追问时把上一轮问题带进检索 query，否则「那她呢」这类句子检索不到「她」是谁。"""
    if not history:
        return question
    prev = history[-1]["q"]
    follow = len(question) <= 14 or any(w in question for w in ("那", "这", "她", "他", "它", "呢", "还有", "那个", "这个"))
    return f"{prev} {question}" if follow else question


def answer(question, k=TOP_K, history=None):
    t0 = time.time()
    history = history or []
    hits = search(search_query(question, history), STATE["items"], STATE["vecs"], k)
    reply = generate(question, hits, STATE["items"], history=history)
    sources = []
    for n, (i, score) in enumerate(hits, 1):
        it = STATE["items"][i]
        sources.append({
            "n": n,
            "score": round(score, 4),
            "source": it["source"],
            "section": it["section"],
            "excerpt": excerpt(it["text"]),
        })
    return {"answer": reply, "sources": sources, "elapsed": round(time.time() - t0, 2)}


class Handler(BaseHTTPRequestHandler):
    server_version = "GochiusaRAG/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print(f"  {self.address_string()} {fmt % args}", flush=True)

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Access-Code")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ── 口令 ──────────────────────────────────────────────
    def _client_ip(self):
        # 线上跑在网关后面，真实来源在 X-Forwarded-For 第一段；取不到就回落到直连地址
        xff = self.headers.get("X-Forwarded-For") or ""
        return xff.split(",")[0].strip() or self.client_address[0]

    def _code_ok(self, code):
        want = ACCESS["code"]
        if not want:
            return True
        # 浏览器只能发 ASCII 头，所以前端发的是 encodeURIComponent 后的口令；这里先解回来。
        # 比对走 bytes：口令可能含中文，compare_digest 不接受非 ASCII 的 str。
        got = unquote((code or "")).strip()
        return hmac.compare_digest(got.encode("utf-8"), want.encode("utf-8"))

    def _throttled(self, ip):
        now = time.time()
        tries = [t for t in ACCESS["fails"].get(ip, []) if now - t < UNLOCK_WINDOW]
        ACCESS["fails"][ip] = tries
        return len(tries) >= UNLOCK_MAX

    def _unlock(self, payload):
        if not ACCESS["code"]:
            return self._json(200, {"ok": True})
        ip = self._client_ip()
        if self._throttled(ip):
            return self._json(429, {"error": "试错次数太多，等 10 分钟再试"})
        if self._code_ok(str(payload.get("code") or "")):
            ACCESS["fails"].pop(ip, None)
            return self._json(200, {"ok": True})
        ACCESS["fails"].setdefault(ip, []).append(time.time())
        return self._json(401, {"error": "口令不对"})

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._serve_file("index.html")
        if path == "/api/gate":
            return self._json(200, {"required": bool(ACCESS["code"])})
        if path == "/api/health":
            m = STATE["meta"] or {}
            return self._json(200, {
                "ok": bool(m),
                "count": m.get("count"),
                "dim": m.get("dim"),
                "model": m.get("model"),
                "built_at": m.get("built_at"),
            })
        return self._serve_file(path.lstrip("/"))

    def _serve_file(self, rel):
        target = (WEB / rel).resolve()
        if WEB.resolve() not in target.parents and target != WEB.resolve():
            return self._send(403, "forbidden", "text/plain; charset=utf-8")
        if not target.is_file():
            return self._send(404, "not found", "text/plain; charset=utf-8")
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
        }.get(target.suffix.lower(), "application/octet-stream")
        self._send(200, target.read_bytes(), ctype)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/api/chat", "/api/unlock"):
            return self._json(404, {"error": "未知接口"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "Content-Length 无效"})
        if n <= 0 or n > MAX_BODY:
            return self._json(400, {"error": "请求体为空或过大"})
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._json(400, {"error": "请求体不是合法 JSON"})

        if path == "/api/unlock":
            return self._unlock(payload)

        # 提问才花钱，口令只拦这里。头优先（浏览器用），没有就认 body 里的 code（方便 curl 直接发中文）
        code = self.headers.get("X-Access-Code")
        if not code and isinstance(payload.get("code"), str):
            code = payload["code"]
        if not self._code_ok(code):
            return self._json(401, {"error": "需要口令", "needCode": True})

        q = payload.get("question")
        q = q.strip() if isinstance(q, str) else ""
        if not q:
            return self._json(400, {"error": "question 不能为空"})
        if len(q) > MAX_Q:
            return self._json(400, {"error": f"问题太长，最多 {MAX_Q} 字"})
        history = clean_history(payload.get("history"))
        try:
            k = max(1, min(int(payload.get("k") or TOP_K), 10))
        except (TypeError, ValueError):
            k = TOP_K

        try:
            return self._json(200, answer(q, k, history))
        except AppError as e:
            # 配置 / 额度 / key 失效这类问题：原因本来就是给人看的，原样返回，前端能显示
            print(f"[服务不可用] {e}", flush=True)
            return self._json(503, {"error": str(e)[:300]})
        except RuntimeError as e:
            print(f"[上游错误] {e}", flush=True)
            return self._json(502, {"error": "生成服务暂时不可用，稍后重试", "detail": str(e)[:200]})
        except Exception:
            traceback.print_exc()
            return self._json(500, {"error": "服务内部错误"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = ap.parse_args()

    load_env()
    ACCESS["code"] = (os.environ.get("ACCESS_CODE") or "").strip()
    init_index()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"服务已启动：http://127.0.0.1:{args.port}  （Ctrl+C 退出）", flush=True)
    print("口令校验：已开启（/api/chat 需 X-Access-Code）" if ACCESS["code"] else "口令校验：未开启（ACCESS_CODE 为空）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
