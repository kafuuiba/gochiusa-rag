"""公共层：路径、环境变量、HTTP 重试。不依赖任何第三方库。"""
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "raw"
DATA = ROOT / "data"
DATA.mkdir(parents=True, exist_ok=True)


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


_utf8()


# 文件名后缀约定：保登心爱-主要角色01.html / 提比-兔子01.html / 青山Blue Mountain-配角01.html
# 后缀 = 角色定位（主要角色 / 配角 / 兔子 / 场所 …）+ 可选序号。
# 引用时只显示词条名，定位和序号单独抽出，供分类和检索加权用。
_SUF_SEP = re.compile(r"[-_－—·\s]+(?P<role>[^\d\-_－—·\s]{1,8}?)\s*(?P<seq>\d{1,4})?$")
_SUF_BARE = re.compile(r"[-_－—·\s]*(作品主条目|主条目)$")
_PREFIX_NUM = re.compile(r"^\d{1,2}[-_.、\s]+")

# 只有这些定位词才会被当成后缀剥掉，免得把「请问您今天要来点兔子吗？」这类真名切坏
ROLES = ("主要角色", "角色", "人物", "配角", "次要角色", "其他角色", "角色组合",
         "兔子", "场所", "店铺", "团体", "企划", "愚人节", "列表", "词条", "条目", "主条目", "作品主条目")
# 后缀式匹配：出现「重要配角」「章节列表」这类没列进白名单的说法也能认出来
ROLE_SUFFIX = ("角色", "配角", "人物", "兔子", "场所", "店铺", "团体",
               "企划", "愚人节", "列表", "条目", "相关")


def _is_role(word):
    return word in ROLES or any(word.endswith(s) for s in ROLE_SUFFIX)


def parse_stem(stem):
    """文件名 -> (词条名, 角色定位)。定位为空表示这是总表/普通词条。"""
    s = _PREFIX_NUM.sub("", stem.strip())
    role = ""
    m = _SUF_BARE.search(s)
    if m and m.start() > 0:
        return s[: m.start()].strip(), "总表"
    m = _SUF_SEP.search(s)
    if m and m.start() > 0 and _is_role(m.group("role")):
        role = m.group("role")
        s = s[: m.start()].strip()
    return s or stem, role


def entry_name(stem):
    """只要词条名。"""
    return parse_stem(stem)[0]


def load_env():
    """读项目根目录的 .env，不覆盖已有的系统环境变量。"""
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env(key, default=""):
    return (os.environ.get(key) or default).strip()


def post_json(url, payload, headers=None, retries=4, timeout=180):
    """带指数退避的 POST。4xx（除 429）直接抛，不重试。"""
    last = None
    for i in range(retries):
        try:
            r = requests.post(url, json=payload, headers=headers or {}, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            body = r.text[:400]
            if r.status_code in (429, 500, 502, 503, 504):
                last = RuntimeError(f"HTTP {r.status_code}: {body}")
            else:
                raise RuntimeError(f"HTTP {r.status_code}: {body}")
        except requests.RequestException as e:
            last = e
        time.sleep(2 ** i)
    raise last


class AppError(RuntimeError):
    """面向用户的错误（缺配置 / 额度不足 / key 失效）。命令行打印后退出，服务端转成 JSON 返回。

    不能用 sys.exit：在 HTTP 服务线程里 SystemExit 是 BaseException，except Exception 抓不到，
    线程会直接死、连接被切断，网关只看到「上游无响应」并回一个空 502，前端连原因都拿不到。
    """


def die(msg):
    raise AppError(msg)
