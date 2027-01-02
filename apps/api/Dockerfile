# build context 為 repo 根目錄：標準指令需在本映像內執行 pytest、simulator 與 eval
# 版本標籤供辨識、digest 固定實際內容，避免同一份原始碼在不同時間建出不同映像
FROM python:3.12.16-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

# venv 置於 /app 之外，避免與原始碼混在一起
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/apps \
    PATH=/opt/venv/bin:$PATH

WORKDIR /app

RUN pip install --no-cache-dir uv==0.10.12

COPY pyproject.toml uv.lock ./
# 含 dev 相依：容器內需能執行 pytest
RUN uv sync --locked --no-cache

COPY apps/api ./apps/api
COPY apps/simulator ./apps/simulator
COPY eval ./eval
COPY data ./data
COPY scripts ./scripts

RUN useradd --system --no-create-home --uid 10001 app
USER app

EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
