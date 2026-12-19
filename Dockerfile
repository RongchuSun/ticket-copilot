FROM python:3.11.11-slim
RUN pip install --no-cache-dir --timeout 120 --retries 3 uv==0.13.6
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN UV_HTTP_TIMEOUT=180 uv sync --frozen --no-dev
COPY . .
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
RUN python -m data.generate
EXPOSE 8000 8001 8501
CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
