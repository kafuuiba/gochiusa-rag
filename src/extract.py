"""从保存下来的百科 HTML 里抽正文，输出结构化的块序列。

只用标准库 html.parser。输出形如：
    {"kind": "h", "level": 2, "text": "角色简介"}
    {"kind": "p", "text": "她话少、怕生……"}

优先只在 #mw-content-text / .mw-parser-output 范围内取；
没找到容器或取到的内容太少，就退回全文模式再试一次。
"""
import json
import os
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common import DATA, RAW  # noqa: E402

SKIP_TAGS = {
    "script", "style", "noscript", "nav", "footer", "header",
    "form", "iframe", "svg", "button", "input", "select", "textarea",
}
SKIP_CLASS_KEYS = (
    "navbox", "toc", "mw-editsection", "reference", "noprint",
    "sidebar", "catlinks", "printfooter", "mw-jump-link", "ambox",
    "metadata", "sistersitebox", "mw-references", "infobox-image",
    "mw-cite-backlink", "navigation-not-searchable", "mw-indicators",
    "footer", "cookie", "advert", "banner", "share",
    "mw-navigation", "site-navigation", "menu", "header",
)
CONTENT_IDS = ("mw-content-text", "content", "article")
CONTENT_CLASSES = ("mw-parser-output", "markdown-body", "article-content")

BLOCK_TAGS = {
    "p", "li", "dd", "dt", "blockquote", "h1", "h2", "h3", "h4", "h5",
    "h6", "tr", "div", "section", "pre", "figcaption", "ul", "ol", "dl",
}
# li 只用来断行，不触发整块 flush，否则同一个列表会被拆成好几块
FLUSH_ON_START = BLOCK_TAGS - {"li"}
HEAD_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
LIST_TAGS = {"ul", "ol", "dl"}

WS = re.compile(r"[ \t\u00a0\u3000]+")
MULTI_NL = re.compile(r"\n{3,}")
CELL_SEP = "\x00"      # 单元格边界占位符，行结束时换成 " | "


class _Extractor(HTMLParser):
    def __init__(self, only_content=True):
        super().__init__(convert_charrefs=True)
        self.only_content = only_content
        self.stack = []          # [(tag, skipped)]
        self.blocks = []         # [{"kind","level","text"}]
        self.buf = []
        self.head_level = 0      # >0 表示当前在标题里
        self.in_content = False
        self.content_seen = False
        self.tr_depth = 0        # >0 表示在表格行内，此时块级标签不再断块

    def _in_skip(self):
        return any(s for _, s in self.stack)

    def _is_skip(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        aid = a.get("id") or ""
        if tag in SKIP_TAGS:
            return True
        if any(k in cls for k in SKIP_CLASS_KEYS):
            return True
        if any(k in aid for k in SKIP_CLASS_KEYS):
            return True
        return False

    def _is_content_root(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        aid = a.get("id") or ""
        if any(x in aid for x in CONTENT_IDS):
            return True
        if any(x in cls for x in CONTENT_CLASSES):
            return True
        return False

    def handle_starttag(self, tag, attrs):
        skip = self._in_skip() or self._is_skip(tag, attrs)
        self.stack.append((tag, skip))
        if skip:
            if not self.tr_depth:
                self.flush()
            return
        if self.only_content and not self.in_content and self._is_content_root(tag, attrs):
            self.in_content = True
            self.content_seen = True
        if tag == "tr":
            # 表格行整体成块，单元格之间用 " | " 分隔——
            # 否则「漫画 1-2 / 动画 1-1」会粘成「1-21-1」，出处就废了
            if not self.tr_depth:
                self.flush()
            self.tr_depth += 1
            return
        if self.tr_depth:
            return              # 行内不再断块
        if tag in FLUSH_ON_START:
            self.flush()
            self.head_level = int(tag[1]) if tag in HEAD_TAGS else 0

    def handle_endtag(self, tag):
        found = False
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                found = True
                popped = self.stack[i:]
                del self.stack[i:]
                if any(s for _, s in popped):
                    return
                break
        if not found:
            return

        if tag in ("td", "th"):
            if self.tr_depth:
                self.buf.append(CELL_SEP)
            return
        if tag == "tr":
            if self.tr_depth:
                self.tr_depth -= 1
                if not self.tr_depth:
                    self.emit_row()
            return
        if tag in BLOCK_TAGS:
            if self.tr_depth:
                return
            if tag in ("li", "dd", "dt") and any(t in LIST_TAGS for t, _ in self.stack):
                self.buf.append("\n")   # 列表项之间换行，但不分块
            else:
                self.flush()
                self.head_level = 0

    def handle_data(self, data):
        if self._in_skip():
            return
        if self.only_content and not self.in_content:
            return
        t = WS.sub(" ", data)
        if t.strip():
            self.buf.append(t)

    def emit_row(self):
        """把一行表格输出成「甲 | 乙 | 丙」，保持列对应关系。"""
        raw = "".join(self.buf)
        self.buf = []
        cells = []
        for c in raw.split(CELL_SEP):
            c = WS.sub(" ", c).strip()
            if c:
                cells.append(c)
        text = " | ".join(cells)
        text = MULTI_NL.sub(" ", text).strip()
        if len(text) < 2:
            return
        self.blocks.append({"kind": "p", "text": text})

    def flush(self):
        if not self.buf:
            return
        # 用空串拼接，避免 <b> 这类行内标签在字间塞入多余空格
        text = "".join(self.buf)
        self.buf = []
        text = WS.sub(" ", text).strip()
        text = MULTI_NL.sub("\n", text)
        if len(text) < 2:
            return
        if self.head_level:
            self.blocks.append({"kind": "h", "level": self.head_level, "text": text})
        else:
            self.blocks.append({"kind": "p", "text": text})


def _run(html, only_content):
    p = _Extractor(only_content=only_content)
    p.feed(html)
    p.flush()
    return p.blocks, p.content_seen


def parse_html(html):
    """找到正文容器就信它；连容器都没认出来才退回全文模式。"""
    blocks, seen = _run(html, True)
    total = sum(len(b["text"]) for b in blocks)
    if not seen or total < 200:
        blocks, _ = _run(html, False)
    return blocks


# 站点公告 / 欢迎编辑提示，不是条目内容。按文字剔除，不按容器剔除：
# 容器类名（nomobile 等）很容易因为标签不闭合而把整篇正文一起吞掉。
NOISE = (
    "萌娘百科欢迎您光临",
    "欢迎正在阅读这个条目的您协助",
    "编辑前请阅读Wiki入门",
    "萌娘百科祝您在本站度过愉快的时光",
)


def clean_blocks(blocks):
    """去掉重复块、过短块、只剩标点的块、站点提示块。"""
    out, seen = [], set()
    for b in blocks:
        t = b["text"].strip()
        if len(t) < 4 and b["kind"] == "p":
            continue
        if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", t):
            continue
        if any(n in t for n in NOISE):
            continue
        key = t[:60]
        if key in seen:
            continue
        seen.add(key)
        b = dict(b, text=t)
        out.append(b)
    return out


def main():
    if len(sys.argv) >= 2:
        targets = [Path(sys.argv[1])]
    else:
        targets = sorted(RAW.glob("*.html")) + sorted(RAW.glob("*.htm"))
    if not targets:
        print("raw/ 里没有 HTML 文件")
        return
    for f in targets:
        html = f.read_text(encoding="utf-8", errors="ignore")
        blocks = clean_blocks(parse_html(html))
        chars = sum(len(b["text"]) for b in blocks)
        heads = sum(1 for b in blocks if b["kind"] == "h")
        out = DATA / (f.stem + ".blocks.jsonl")
        with out.open("w", encoding="utf-8") as fh:
            for b in blocks:
                fh.write(json.dumps(b, ensure_ascii=False) + "\n")
        print(f"{f.name}: {len(blocks)} 块 / {chars} 字 / {heads} 个标题 -> {out.name}")


if __name__ == "__main__":
    main()
