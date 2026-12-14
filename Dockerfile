# ---------- 阶段一：构建前端 ----------
# 前端是 Vite + React + TS + Tailwind，必须先编译成静态文件。
# 单独一个阶段的好处：Node 工具链和 node_modules 不会进最终镜像。
FROM node:22-alpine AS web

# 构建期的包源。默认走官方源；在拉取慢的网络里可以覆盖，不影响默认行为：
#   docker compose build --build-arg NPM_REGISTRY=https://registry.npmmirror.com
ARG NPM_REGISTRY=https://registry.npmjs.org

WORKDIR /web
# 先拷 lockfile 再装，依赖没变就命中缓存
COPY web/package.json web/package-lock.json ./
RUN npm config set registry "$NPM_REGISTRY" && npm ci

COPY web/ ./
# vite.config 里的 outDir 指向仓库内的 static 目录，镜像里改成独立目录，
# 最后由运行时阶段统一拷进去
RUN npx vite build --outDir /web/dist --emptyOutDir

# ---------- 阶段二：运行时 ----------
FROM python:3.13-slim

# 3.13 而不是 3.14：sitecustomize.py 那个 os.mkdir 补丁是为 Windows + 3.14 准备的，
# Linux 上不需要，装上反而会多一层隐式行为。
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AGENT_LOG_DIR=/app/data/logs \
    AGENT_DB_PATH=/app/data/agent.db \
    AGENT_WORKSPACE_ROOT=/app/work

WORKDIR /app

# Node runs the game verifier. Git snapshots the workspace revision for blind reviews.
RUN apt-get update && apt-get install -y --no-install-recommends nodejs git && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY cli ./cli
COPY server ./server
COPY evals/*.py ./evals/
# 同上：默认官方 PyPI，网络慢时可覆盖
#   docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" ".[web]"

# 用刚构建的产物覆盖仓库里提交的那份，保证镜像里的前端和源码一致
COPY --from=web /web/dist/ ./server/web/static/

# 非 root：容器里 agent 能执行任意命令，这一层就是最后的安全边界
RUN useradd --create-home --uid 10001 agent && \
    mkdir -p /app/data/logs /app/data/weblogs /app/work && \
    chown -R agent:agent /app
USER agent

EXPOSE 8000

# 只读接口 /api/runs 不需要登录，拿它做健康检查正好
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/runs', timeout=4).status==200 else 1)"

# 必须单 worker：run 的执行状态（_PROCS 注册表）在进程内，多 worker 会分裂
CMD ["agent", "web", "--host", "0.0.0.0", "--port", "8000"]
