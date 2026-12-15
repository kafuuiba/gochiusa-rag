# 点兔考据助手

基于 RAG 的《请问您今天要来点兔子吗？》资料问答。问「某个情节是否真的存在」「某个角色是不是这种性格」，它会从词条原文里找依据来回答，并标出出处，而不是凭印象编。

## 为什么做这个

原作的四格漫画、动画三季、剧场版，加上大量衍生内容，考据类问题散落在不同词条的段落里。手动翻页面能找到，但很慢；直接问通用大模型，它会编——这类问题最怕的就是听起来很像但根本不存在的情节。

所以做的不是「让模型多知道点点兔」，而是「让模型的回答能被原文核对」。

## 数据来源与授权

语料来自 [萌娘百科](https://zh.moegirl.org.cn) 的相关词条，正文采用 **CC BY-NC-SA 4.0** 协议。

因此本项目：

- 仅用于非商业用途
- 每个回答都标注来源词条与章节，`data/chunks.jsonl` 中保留 `source` 字段
- 同样以 **CC BY-NC-SA 4.0** 协议开放

词条原文版权归萌娘百科及其贡献者所有。若原作者或平台要求，可随时移除对应语料。

## 架构

```
raw/*.html          手动保存的词条页面
   │  extract.py    标准库 html.parser 抽正文，剔除导航/目录/脚注/信息框；表格按行成块
   ▼
blocks（段落 + 标题层级）
   │  chunk.py      按标题分节，节内按 420 字打包，跨块带一段重叠
   ▼
chunks.jsonl        每块带 source / section / role，向量化时拼上「词条·章节」作上下文
   │  embed.py      bge-m3，1024 维，L2 归一化
   ▼
vectors.npy         归一化后的向量矩阵，余弦相似度直接退化为点积
   │  rag.py        问题向量化 → Top-K → 拼 prompt → 生成 + 引用
   ├─────────────→ 命令行：答案 + [编号] 依据
   │  server.py     索引常驻内存，POST /api/chat
   ▼
web/index.html      单页前端，引用号可点，跳到对应原文段落
```

## 目录

```
点兔知识库/
├─ raw/              词条 HTML（自己存，不入库）
├─ data/             切块结果与向量（可重建，不入库）
├─ src/
│  ├─ common.py      路径、.env、带退避的 HTTP、文件名词条名与定位解析
│  ├─ extract.py     HTML → 结构化块
│  ├─ chunk.py       块 → 检索单元
│  ├─ embed.py       embedding 调用与归一化
│  ├─ build_index.py 一条命令建库
│  ├─ outline.py     抽内链，盘点该存哪些词条
│  ├─ rag.py         检索 + 生成（命令行）
│  └─ server.py      HTTP 服务（/api/chat + 静态前端）
├─ web/index.html    单页前端，零外部依赖
├─ Dockerfile
├─ 词条清单.md        该存哪些、哪些别碰（人工维护）
├─ 词条结构图.md      主条目全部内链的自动清单（脚本生成）
├─ .env.example
└─ requirements.txt  只有 requests 和 numpy
```

## 用法

**1. 准备语料**

浏览器打开词条页面，`Ctrl+S` 存成「网页，仅 HTML」放到 `raw/`，文件名就是词条名（如 `香风智乃.html`）。

文件名还承担**角色定位**：`香风智乃-主要角色02.html`、`提比-兔子01.html`、`青山Blue Mountain-配角01.html`。系统会把「定位」解析成单独的 `role` 字段写进 `data/chunks.jsonl`，词条名只保留前面部分——引用时显示「香风智乃」，不显示序号和定位。

这么设计是因为萌娘百科的角色分级偏旧（比如把后来剧情戏份很重的神沙姐妹仍列在末尾）。定位以你的判断为准，改文件名就能改分级，不用动代码。目前认得的定位词在 `src/common.py` 的 `ROLES` 里，加新词只需改那一行。

存之前先看 `词条清单.md`：一共 171 个内链，但只有 33 个值得存，通用概念和声优、公司类页面存进来会污染检索。

想重新盘一遍缺口，跑：

```bash
python outline.py              # 全部 HTML 的内链
python outline.py 作品主条目    # 只看某个词条
```

**2. 配置 key**

```bash
cp .env.example .env
```

`.env` 里填：

| 变量 | 用途 | 默认值 |
|---|---|---|
| `SILICONFLOW_API_KEY` | 算向量 | 硅基流动，`BAAI/bge-m3`（1024 维） |
| `CHAT_API_KEY` | 生成回答 | 可以和上面填同一个 key |
| `CHAT_BASE` | 生成服务地址 | `https://api.siliconflow.cn/v1` |
| `CHAT_MODEL` | 生成模型 | `deepseek-ai/DeepSeek-V3` |

**一个硅基流动账号就能跑通全流程**，因为它的模型广场同时提供 embedding 和对话模型。DeepSeek 官方 API 没有 embedding 接口，如果坚持用官方生成，改三行 `CHAT_*` 即可——代码按 OpenAI 兼容格式写，换任何供应商都只改 `.env`。

**3. 建库**

```bash
cd src
python build_index.py
```

**4. 提问**

```bash
python rag.py "智乃的性格真的是内向吗"
python rag.py -k 8 --show "心爱为什么住在 Rabbit House"   # 多召回几条并打印原文
python rag.py                                             # 交互模式
```

**5. 起服务**

```bash
python src/server.py                 # http://127.0.0.1:8000
python src/server.py --port 9000     # 换端口
PORT=8080 python src/server.py       # 环境变量（部署平台用这个）
```

打开页面就能问。索引只在启动时读一次，789 块 × 1024 维常驻内存约 3 MB。

### 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/` | 前端单页 |
| `GET` | `/api/health` | 返回块数、维度、模型名、建库时间 |
| `GET` | `/api/gate` | `{"required": true/false}`，告诉前端要不要弹口令框 |
| `POST` | `/api/unlock` | `{"code": "..."}` → `{"ok": true}`，错 401，试错过多 429 |
| `POST` | `/api/chat` | `{"question": "...", "k": 5, "history": [{"q": "...", "a": "..."}]}` → `{"answer", "sources", "elapsed"}`，需带 `X-Access-Code`；`history` 可选，取最近 3 轮 |

```bash
curl -s -X POST http://127.0.0.1:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"question":"纱路在哪里打工","code":"你的口令"}'
```

口令也可以走 `X-Access-Code` 头，但 **HTTP 头只能放 ASCII**，中文要先用 `encodeURIComponent` 编码（前端就是这么做的）；命令行里直接写中文最省事的方式是放进 body 的 `code` 字段。

`sources` 每项含 `n`（对应答案里的 `[n]`）、`score`（余弦相似度）、`source`（词条名）、`section`（章节路径）、`excerpt`（原文摘录）。前端把 `[n]` 渲染成可点的小角标，点了滚到对应段落并高亮。

### 提问口令

公开链接最怕的不是被看，是被**问**——每次提问都要调 embedding 和对话模型，烧的是账号额度。`.env` 里填一行就开启：

```bash
ACCESS_CODE=卡布奇诺
```

中文、空格、符号都行；留空则完全不校验，本地调试不受影响。开启后：

- 页面先显示一个口令框，输对了才露出提问区，口令存 `localStorage`，下次免输
- `/api/chat` 不带口令一律 401，所以**直接 curl 接口也拿不到答案**
- `/api/unlock` 同一 IP 10 分钟内错 8 次就锁 10 分钟，挡得住暴力猜
- 只在 `/api/chat` 上校验，首页、健康检查、静态资源不拦，抓取页面的人看不到答案

口令可以是中文，因为传输做了两层处理：前端发头前 `encodeURIComponent`，服务端 `unquote` 解回来再比；比对走 `hmac.compare_digest` 的 **bytes** 形式（`compare_digest` 不接受非 ASCII 的 `str`，直接传中文会抛 `TypeError`）。

这一层不是账号体系：只有一条口令，所有人共用，谁问过、问了几次都不知道。要按人区分、要封人、要看提问记录，得上真正的登录（云服务的 auth 模块）。

**6. Docker**

```bash
docker build -t gochiusa-rag .
docker run -p 8000:8000 \
  -e SILICONFLOW_API_KEY=sk-xxx \
  -e CHAT_MODEL=deepseek-ai/DeepSeek-V3 \
  gochiusa-rag
```

镜像里带 `data/`（切块 + 向量），启动即用，不需要在容器里重新向量化。`raw/` 不进镜像——词条原文体积大且受 CC BY-NC-SA 约束，只保留派生的切块结果。

## 关键设计

**只答资料里的内容。** prompt 里明确要求：资料不足就说「现有资料里没有提到这一点」，不允许用模型自身知识补充。这类考据问题的错误代价比「答不出来」高得多。

**强制引用。** 每个结论后标 `[编号]`，编号对应到具体词条和章节，用户可以回原文核对。这是对幻觉最直接的约束。

**向量化带上下文，引用不带。** `embed_text` 是「词条名 · 章节 + 正文」，让「智乃」这个章节的段落天然靠近「智乃」相关的问题；展示给用户的 `text` 只有正文，保持干净。

**表格按行走，列不揉。** 萌百的关键信息大量在表格里——「某情节是漫画第几卷第几话、动画第几季第几话」「角色歌的演唱者与专辑」。抽取器对 `<tr>` 单独处理，一行一块，单元格之间用 ` | ` 分隔：

```
1-2 | 1-1 | 两人初次见面当天做晚饭时，在心爱的诱导下叫了姐姐。
```

如果按单元格切块，「1-2」「1-1」「剧情描述」会变成三个互不相关的碎片，命中「1-2」也拼不回它对应哪段剧情，出处就废了。折叠表（`mw-collapsed`）照样抽，因为 HTML 里内容是全的，只是 CSS 隐藏。

**自己实现检索。** 没引入向量数据库，`vectors @ qv` 就是全部检索逻辑。几百到几千块的规模下，这比引入 Chroma 更快也更好讲——余弦相似度、归一化、Top-K 都在明面上。

**索引与查询的模型必须一致。** `rag.py` 会比对 `data/meta.json` 里记录的模型名，不一致直接报错退出，避免用 A 模型建的库被 B 模型查询（坐标系不同，结果全错）。

## 踩坑记录

**1. 被页面容器的 `class` 判据吞掉整篇正文。** 顶部有「萌娘百科欢迎您光临…」提示框，想按类名（`gochiusatop`）整块剔除。结果这类页面的 `div` 经常不闭合，跳过标记沿标签栈一路蔓延，心爱词条从 9,192 字掉到 22 字。改成：抽取阶段不按类名判容器，清洗阶段按**文字内容**匹配，删掉提示块。

**2. 表格三列粘成一串。** `td` 被当普通文本首尾相接，`1-2 | 1-1 | 剧情` 变成 `1-21-1`，人分不出哪列是漫画话数、哪列是动画话数。修法：`<tr>` 一行成块、单元格用 ` | ` 分隔（见「关键设计」）。顺带纠正一个误判：原以为这张表「丢了 1,500 字」，其实内容一直在，只是格式坏了。

**3. 中文口令撞了两堵墙。** HTTP 头只许 ASCII，`fetch` 发 `X-Access-Code: 卡布奇诺` 直接抛 `Invalid character in header content` → 前端 `encodeURIComponent`、服务端 `unquote` 解回来；`hmac.compare_digest` 也不接受含非 ASCII 的 `str` → 两边先 `.encode("utf-8")` 再比 bytes。

**4. `die()` 的 `sys.exit` 让服务线程静默死掉。** `sys.exit` 抛 `SystemExit`（`BaseException`），`except Exception` 抓不到。服务线程退出、连接断开、网关只回一个空 502，前端 `r.json()` 解析失败显示「连不上服务」——看着像整站挂了，其实只是上游 key 失效。修法：`die()` 改抛 `AppError(RuntimeError)`，`server.py` 捕获后返回 `503 {"error": ...}`；前端 `r.json().catch(() => ({}))` 兜住空响应。

**5. 237MB 的页面图片跟着项目上传。** `raw/` 里除了 HTML 还有 38 个 `*_files` 图片目录，每次发布要把 `raw` 临时移出再移回。修法：图片目录移到项目外的 `05_求职面试/点兔知识库_图片附件/`，`raw/` 只留 38 个 HTML（约 43MB），部署不再搬。

## 已知局限

- **切块是字数驱动的，不理解语义边界**，偶尔会把一个话题切成两块。更优解是语义切分或按段落边界贪心，成本更高。
- **单路向量召回**，同义词、专有名词缩写可能召回不准。加关键词检索做混合召回是下一步。
- **没有 rerank**，Top-K 直接进 prompt。
- **多轮对话的指代处理很朴素**：前端带最近 3 轮 `{q, a}`，追问（短句或含「那/她/它/这」等）时把「上一轮问题 + 当前问题」拼成检索 query。没有专门的指代消解模型，超过 3 轮或跨话题追问会失效。
- **口令是唯一门槛，没有账号体系**。`/api/chat` 需 `X-Access-Code`，同一 IP 10 分钟错 8 次锁 10 分钟；没有多用户、登录、审计和结果缓存。谁问过、问了多少查不到。
- **key 跟着环境变量走**。拿到口令的人提问都会消耗 `.env` 里的额度。
- **Dockerfile 没实跑过**。本机没装 Docker，镜像构建未验证；当前线上是云沙箱直接跑 `python src/server.py`。

## 路线图

- [x] HTTP 接口 `/api/chat` + 单页前端（标准库 `http.server`，零框架依赖）
- [x] 提问口令 + 试错限流
- [x] 公网可访问（沙箱 + 网关，`?sharecode=` 放行）
- [ ] Docker 镜像实跑（Dockerfile 已写，未构建验证）
- [ ] 评测集 `eval.py`（固定题 → 命中率，改动前后的基线）
- [ ] 混合检索（向量 + BM25）+ rerank
- [x] 多轮对话（前端带最近 3 轮 history，服务端无状态）；会话持久化未做
- [ ] 扩充语料到动画分集、漫画单行本

## 授权

代码 MIT。语料 CC BY-NC-SA 4.0，来源萌娘百科。
