# build context 為 repo 根目錄：標準指令需在本映像內執行 pytest、simulator 與 eval
FROM python:3.12-slim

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
RUN uv sync --frozen --no-cache

COPY apps/api ./apps/api
COPY apps/simulator ./apps/simulator
COPY eval ./eval
COPY data ./data

RUN useradd --system --no-create-home --uid 10001 app
USER app

EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
