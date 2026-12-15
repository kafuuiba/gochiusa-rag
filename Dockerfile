# 点兔考据助手 · 检索问答服务
#
# 构建：
#   docker build -t gochiusa-rag .
# 运行（key 用环境变量传，不要把 .env 打进镜像）：
#   docker run -p 8000:8000 \
#     -e SILICONFLOW_API_KEY=sk-xxx \
#     -e CHAT_MODEL=deepseek-ai/DeepSeek-V3 \
#     gochiusa-rag
#
# 镜像里已包含 data/（切块 + 向量），启动时直接加载，不需要重新向量化。
# 要更新语料，在本地跑 build_index.py 后重新构建镜像。

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PORT=8000

WORKDIR /app

# 依赖单独一层，改代码不用重装
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY web ./web
COPY data ./data

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
  CMD python -c "import sys,urllib.request;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=3).status==200 else 1)"

CMD ["python", "src/server.py"]
