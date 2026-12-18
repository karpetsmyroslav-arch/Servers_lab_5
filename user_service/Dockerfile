# Контекст збірки - корінь репозиторію (потрібна тека proto/):
#   docker build -f user_service/Dockerfile .

# Етап 1: залежності у віртуальному середовищі та генерація gRPC stubs
FROM python:3.13-slim AS builder

RUN python -m venv /venv
COPY user_service/requirements.txt .
RUN /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.txt

COPY proto /build/proto
RUN /venv/bin/python /build/proto/generate.py /build/out

# Етап 2: фінальний образ лише із середовищем, кодом і stubs
FROM python:3.13-slim

ENV PATH="/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_APP=app \
    HTTP_PORT=8080 \
    GRPC_PORT=50051

RUN useradd --system --no-create-home appuser
WORKDIR /srv

COPY --from=builder /venv /venv
COPY --from=builder /build/out/auth_grpc ./auth_grpc
COPY user_service/app ./app
COPY user_service/migrations ./migrations
COPY user_service/docker-entrypoint.sh ./

USER appuser
# 8080 - REST API, 50051 - gRPC (AuthService, UserService)
EXPOSE 8080 50051

HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-m", "app.healthcheck"]

# Спершу застосовуються міграції, потім стартують gRPC-сервер і gunicorn
ENTRYPOINT ["sh", "/srv/docker-entrypoint.sh"]
CMD ["python", "-m", "app.serve"]
