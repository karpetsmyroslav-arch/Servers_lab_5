"""Healthcheck контейнера: REST API готовий і gRPC-порт приймає з'єднання.

    python -m app.healthcheck

Код виходу 0 - обидва інтерфейси працюють, 1 - ні.
"""

import os
import sys
import urllib.request

import grpc

TIMEOUT_SECONDS = 2


def main():
    http_port = os.environ.get("HTTP_PORT", "8080")
    grpc_port = os.environ.get("GRPC_PORT", "50051")
    try:
        url = f"http://127.0.0.1:{http_port}/healthz/ready"
        urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS)
        with grpc.insecure_channel(f"127.0.0.1:{grpc_port}") as channel:
            grpc.channel_ready_future(channel).result(timeout=TIMEOUT_SECONDS)
    except Exception as error:  # noqa: BLE001 - будь-яка помилка означає "не готовий"
        print(f"unhealthy: {error!r}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
