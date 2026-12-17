# 点兔考据助手 · gochiusa-rag

基于 RAG 的《请问您今天要来点兔子吗？》考据问答：只依据萌娘百科词条内容作答，每条结论标注 `[n]` 引用、可对照原文；资料里没有就直说没有。

## 特性

- **语料**：38 个词条、789 个检索块（约 26 万字）
- **检索**：bge-m3（1024 维）+ 余弦相似度 Top-5；无向量数据库，索引常驻内存
- **回答**：prompt 约束「只依据资料 / 强制标注引用 / 资料不足拒答」
- **多轮追问**：携带最近 3 轮上下文，支持「那她妈妈呢」这类指代追问
- **零框架依赖**：后端标准库 `http.server`，前端单页无外部依赖
- **Docker**：镜像约 292MB，一条命令启动

## 流程

```
词条 HTML → 提取正文（去导航/脚注，表格按行分列）→ 按标题切块（420 字）
        → bge-m3 向量化 → 问题向量化 → 余弦 Top-K
        → 拼接资料与问题 → 生成带引用的回答 → 前端 [n] 跳转原文
```

## 快速开始

### Docker

```bash
docker build -t gochiusa-rag .
docker run --rm -p 8000:8000 --env-file .env gochiusa-rag
```

> 镜像需要 `data/`（切块与向量），首次先跑一次 `python src/build_index.py`。

### 本地

```bash
pip install -r requirements.txt
cp .env.example .env          # 填 SILICONFLOW_API_KEY 等配置
python src/build_index.py     # 需要 raw/ 下的词条 HTML
python src/server.py          # http://127.0.0.1:8000
```

- `raw/`（词条原文）与 `data/`（切块 + 向量）不入库，按需自建
- `ACCESS_CODE` 可选：设置后需先输入口令，`/api/chat` 带 `X-Access-Code`

## 语料与索引

仓库只含代码（约 50 KB）；`raw/` 词条原文与 `data/` 索引不入库，所以直接下载 ZIP 只有代码。

- **直接体验**：到 [Releases](https://github.com/kafuuiba/gochiusa-rag/releases) 下载 `data-index-v1.zip`（约 2.2 MB），解压到仓库根目录得到 `data/`，配好 `.env` 后 `python src/server.py` 即可（也可 `docker build/run`）
- **重建 / 扩充语料**：按 `词条清单.md` 把词条 HTML 存到 `raw/`（文件名即词条名，如 `香风智乃.html`，可带 `-主要角色01` 这类定位后缀），再跑 `python src/build_index.py`

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/chat` | `{question, code?, history?}` → `{answer, sources, elapsed}` |
| GET | `/api/health` | 索引状态（块数、维度、模型、建库时间） |
| GET | `/api/gate` | 是否需要口令 |
| POST | `/api/unlock` | 校验口令 |

## 目录

```
src/       抽取、切块、向量化、检索、生成、HTTP 服务
web/       单页前端
data/      切块结果与向量（可重建，不入库）
raw/       词条 HTML（不入库）
Dockerfile / requirements.txt / .env.example
```

## 已知局限

- 单路向量召回，专有名词偶有召回不准；未做混合检索与 rerank
- 切块按字数而非语义边界
- 多轮仅保留最近 3 轮，超出后指代失效
- 单口令访问，无多用户与提问记录

## 授权

- 代码：[MIT](LICENSE)
- 语料：来自 [萌娘百科](https://zh.moegirl.org.cn)，遵循 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)，仅限非商业使用；版权归原作者及平台所有
