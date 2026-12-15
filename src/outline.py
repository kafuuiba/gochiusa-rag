"""从保存下来的词条 HTML 里抽「内链」，还原这篇词条挂接了哪些独立词条。

用途：人工存词条时容易漏，这个脚本按章节把正文里指向其他词条的链接列出来，
已经存进 raw/ 的自动打勾，一眼看出缺口。

只用标准库。链接跳过导航盒、目录、脚注、分类栏，只留正文。
"""
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse, parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import RAW, ROOT, entry_name
from extract import SKIP_CLASS_KEYS, SKIP_TAGS

HOST_HINT = ("moegirl.org.cn",)
SKIP_NS = ("File:", "文件:", "Special:", "特殊:", "Category:", "分类:",
           "Template:", "模板:", "Help:", "帮助:", "Talk:", "讨论:",
           "MediaWiki:", "User:", "用户:", "Portal:", "主题:", "草稿:")
HEAD_TAGS = {"h1", "h2", "h3", "h4", "h5"}
WS = __import__("re").compile(r"[ \t\u00a0\u3000]+")


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []            # [(tag, skipped)]
        self.heads = {}            # level -> 标题文字
        self.path = []             # 当前标题路径
        self.in_head = 0
        self.head_buf = []
        self.a_href = None
        self.a_buf = []
        self.links = []            # [(path, title, text, red)]

    def _skip_now(self):
        return any(s for _, s in self.stack)

    def _is_skip(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        aid = a.get("id") or ""
        if tag in SKIP_TAGS:
            return True
        return any(k in cls for k in SKIP_CLASS_KEYS) or any(k in aid for k in SKIP_CLASS_KEYS)

    def handle_starttag(self, tag, attrs):
        skipped = self._skip_now() or self._is_skip(tag, attrs)
        self.stack.append((tag, skipped))
        if tag in HEAD_TAGS and not skipped:
            self.in_head = int(tag[1])
            self.head_buf = []
        if tag == "a" and not skipped:
            self.a_href = dict(attrs).get("href") or ""
            self.a_buf = []

    def handle_endtag(self, tag):
        if tag in HEAD_TAGS and self.in_head and not self._skip_now():
            text = WS.sub(" ", "".join(self.head_buf)).strip()
            if text:
                self.heads[self.in_head] = text
                for k in list(self.heads):
                    if k > self.in_head:
                        del self.heads[k]
                self.path = [self.heads[k] for k in sorted(self.heads)]
            self.in_head = 0
        if tag == "a" and self.a_href is not None:
            self._take(self.a_href, WS.sub(" ", "".join(self.a_buf)).strip())
            self.a_href = None
            self.a_buf = []
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self._skip_now():
            return
        if self.in_head:
            self.head_buf.append(data)
        if self.a_href is not None:
            self.a_buf.append(data)

    @staticmethod
    def _title_of(href):
        if not href or href.startswith("#") or href.startswith("javascript:"):
            return None, False
        if "redlink=1" in href:
            q = parse_qs(urlparse(href).query)
            t = (q.get("title") or [""])[0]
            return (unquote(t) or None), True
        if href.lower().startswith(("http://", "https://")):
            if not any(h in urlparse(href).netloc for h in HOST_HINT):
                return None, False
        path = urlparse(href).path.strip("/")
        if not path or path.lower().endswith(
                (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")):
            return None, False
        return unquote(path), False

    def _take(self, href, text):
        title, red = self._title_of(href)
        if not title:
            return
        title = title.strip()
        if not title or title.startswith(SKIP_NS):
            return
        self.links.append((tuple(self.path), title, text or title, red))


def parse_file(p):
    lp = LinkParser()
    lp.feed(p.read_text(encoding="utf-8", errors="ignore"))
    return lp.links


def have_index():
    return {entry_name(p.stem) for p in RAW.glob("*.htm*")}


def collect(target=None):
    files = sorted(RAW.glob("*.htm*"))
    if target:
        files = [p for p in files if target in p.stem]
    out = []
    for p in files:
        self_title = entry_name(p.stem)
        seen, rows = set(), []
        for path, title, text, red in parse_file(p):
            if title == self_title:
                continue
            k = (path, title)
            if k in seen:
                for r in rows:
                    if r["key"] == k:
                        r["n"] += 1
                        break
                continue
            seen.add(k)
            rows.append({"key": k, "path": path, "title": title, "text": text,
                         "red": red, "n": 1})
        out.append((self_title, p.name, rows))
    return out


def render(pairs, have):
    L = ["# 点兔词条结构图", "",
         "> 由 `src/outline.py` 从已保存的词条 HTML 自动抽取内链生成。",
         "> `✓` 本地已存 · `·` 未存 · `✗` 红链（萌百上暂无该页面）· `×N` 正文出现次数", ""]
    for self_title, fname, rows in pairs:
        L.append(f"## {self_title}")
        L.append(f"<sub>{fname}</sub>")
        L.append("")
        last = None
        for r in rows:
            sec = " / ".join(r["path"]) if r["path"] else "（无小节）"
            if sec != last:
                L.append(f"\n**{sec}**\n")
                last = sec
            if r["red"]:
                mark = "✗"
            elif r["title"] in have:
                mark = "✓"
            else:
                mark = "·"
            extra = f" `×{r['n']}`" if r["n"] > 1 else ""
            same = "" if r["text"] == r["title"] else f"（显示为「{r['text']}」）"
            L.append(f"- {mark} **{r['title']}**{same}{extra}")
        L.append("")
    return "\n".join(L)


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else None
    pairs = collect(target)
    have = have_index()
    text = render(pairs, have)
    out = ROOT / "词条结构图.md"
    out.write_text(text, encoding="utf-8")

    all_titles = {r["title"] for _, _, rows in pairs for r in rows if not r["red"]}
    missing = sorted(all_titles - have)
    print(text)
    print("\n" + "=" * 60)
    print(f"提到 {len(all_titles)} 个独立词条 | 已存 {len(all_titles) - len(missing)} | 未存 {len(missing)}")
    print(f"未存清单：{'、'.join(missing) if missing else '（全部已存）'}")
    print(f"已写出：{out}")


if __name__ == "__main__":
    main()
