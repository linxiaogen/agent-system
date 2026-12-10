# 单镜像：Python 运行时 + 应用。前端是纯静态单页，不需要 Node 构建阶段
# （原设计写的是「Node 构建 → Python 运行时」多阶段，实际用不上）。
FROM python:3.13-slim

# 3.13 而不是 3.14：sitecustomize.py 那个 os.mkdir 补丁是为 Windows + 3.14 准备的，
# Linux 上不需要，装上反而会多一层隐式行为。
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    # Web 只读接口要能读到这些目录
    AGENT_LOG_DIR=/app/data/logs \
    AGENT_DB_PATH=/app/data/agent.db \
    # 容器里允许 agent 跑 run 的根目录（挂卷进来）
    AGENT_WORKSPACE_ROOT=/app/work

WORKDIR /app

# 先拷依赖清单再装，利用层缓存
COPY pyproject.toml README.md ./
COPY cli ./cli
COPY server ./server
RUN pip install --no-cache-dir ".[web]" && \
    pip install --no-cache-dir "uvicorn>=0.30"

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
