"""Запуск User Service у контейнері: gRPC-сервер і REST API разом.

    python -m app.serve

gRPC-сервер (порт GRPC_PORT, 50051) працює в цьому процесі, REST API -
дочірній процес gunicorn (порт HTTP_PORT, 8080). gunicorn стартує через
fork+exec, тож потоки gRPC у дочірній процес не потрапляють.

SIGTERM (docker stop) зупиняє обидва; якщо gunicorn завершився сам,
зупиняється і gRPC-сервер, а контейнер виходить з тим самим кодом, тож
Docker перезапустить його цілком (restart: unless-stopped).
"""

import logging
import os
import signal
import subprocess
import sys

from app import create_app
from app.grpc_server import create_grpc_server

GRACE_SECONDS = 5

logger = logging.getLogger("user_service")


def gunicorn_command():
    port = os.environ.get("HTTP_PORT", "8080")
    return [
        sys.executable,
        "-m",
        "gunicorn",
        "--bind",
        f"0.0.0.0:{port}",
        "--workers",
        os.environ.get("GUNICORN_WORKERS", "2"),
        "--threads",
        "4",
        "--worker-tmp-dir",
        "/dev/shm",
        "--no-control-socket",
        "--access-logfile",
        "-",
        "app:create_app()",
    ]


def main():
    logging.basicConfig(
        level=logging.INFO, format="[%(asctime)s] [grpc] %(levelname)s %(message)s"
    )
    app = create_app()
    server, port = create_grpc_server(app)
    server.start()
    logger.info("gRPC server listening on port %s", port)

    web = subprocess.Popen(gunicorn_command())

    def stop(signum, _frame):
        logger.info("Received signal %s, shutting down", signum)
        web.terminate()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    exit_code = web.wait()
    server.stop(GRACE_SECONDS).wait()
    logger.info("Stopped (gunicorn exit code %s)", exit_code)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
