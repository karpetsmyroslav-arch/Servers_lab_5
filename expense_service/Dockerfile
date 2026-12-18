# Контекст збірки - корінь репозиторію (потрібна тека proto/):
#   docker build -f expense_service/Dockerfile .

# Етап 1: залежності у віртуальному середовищі та генерація gRPC stubs
FROM python:3.13-slim AS builder

RUN python -m venv /venv
COPY expense_service/requirements.txt .
RUN /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.txt

COPY proto /build/proto
RUN /venv/bin/python /build/proto/generate.py /build/out

# Етап 2: фінальний образ лише із середовищем, кодом і stubs (gRPC-клієнт)
FROM python:3.13-slim

ENV PATH="/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_APP=app \
    USER_SERVICE_GRPC_TARGET=user-service:50051

RUN useradd --system --no-create-home appuser
WORKDIR /srv

COPY --from=builder /venv /venv
COPY --from=builder /build/out/auth_grpc ./auth_grpc
COPY expense_service/app ./app
COPY expense_service/migrations ./migrations
COPY expense_service/docker-entrypoint.sh ./

USER appuser
# 8080 - REST API і JSON-RPC (POST /rpc)
EXPOSE 8080

# Готовність: БД доступна і gRPC-сервер User Service приймає з'єднання
HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz/ready', timeout=3)"]

# Спершу застосовуються міграції, потім запускається сервер.
# Стан зберігається в БД, тому воркерів може бути кілька
ENTRYPOINT ["sh", "/srv/docker-entrypoint.sh"]
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "2", "--threads", "4", "--worker-tmp-dir", "/dev/shm", "--no-control-socket", "--access-logfile", "-", "app:create_app()"]
