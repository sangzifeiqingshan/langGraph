# backend/Dockerfile — 多阶段构建，非 root 运行
FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY pyproject.toml ./
COPY src ./src
RUN pip install --prefix=/install .

FROM python:3.12-slim
RUN useradd -m -u 10001 app
COPY --from=builder /install /usr/local
WORKDIR /app
RUN mkdir -p /data && chown -R app:app /data
COPY --from=builder /build/src ./src
COPY alembic.ini ./
COPY docker-entrypoint.sh ./
RUN chmod +x docker-entrypoint.sh
ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1 SVC_ENV=prod
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["uvicorn", "smartsvc.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
