"""Генерація gRPC stubs з proto/auth.proto.

    python proto/generate.py user_service
    python proto/generate.py expense_service

Створює в указаній теці пакет auth_grpc з модулями auth_pb2 (повідомлення),
auth_pb2_grpc (клієнтські stubs і базові класи серверів) та auth_pb2.pyi
(типи для IDE). Потрібен grpcio-tools з requirements.txt сервісу: тоді
згенерований код і бібліотека protobuf мають сумісні версії.

proto-файл копіюється в тимчасову теку auth_grpc/, тож protoc пише
імпорти у вигляді "from auth_grpc import auth_pb2", а не "import auth_pb2".
"""

import shutil
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

from grpc_tools import protoc

PACKAGE = "auth_grpc"
PROTO = Path(__file__).resolve().parent / "auth.proto"


def generate(output_dir: Path) -> Path:
    package_dir = output_dir / PACKAGE
    shutil.rmtree(package_dir, ignore_errors=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as source_root:
        source = Path(source_root) / PACKAGE / PROTO.name
        source.parent.mkdir()
        shutil.copyfile(PROTO, source)
        # Стандартні .proto (google/protobuf/...) з пакета grpc_tools
        well_known = files("grpc_tools") / "_proto"
        status = protoc.main(
            [
                "grpc_tools.protoc",
                f"--proto_path={source_root}",
                f"--proto_path={well_known}",
                f"--python_out={output_dir}",
                f"--pyi_out={output_dir}",
                f"--grpc_python_out={output_dir}",
                str(source),
            ]
        )
    if status != 0:
        raise SystemExit(f"protoc failed with exit code {status}")

    (package_dir / "__init__.py").write_text(
        '"""Згенеровано з proto/auth.proto командою proto/generate.py."""\n',
        encoding="utf-8",
    )
    return package_dir


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(f"Generated {generate(Path(sys.argv[1]).resolve())}")
