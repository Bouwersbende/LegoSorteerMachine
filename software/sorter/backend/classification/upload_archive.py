"""Local diagnostic archive of the bytes exchanged with Brickognize."""

import json
import shutil
import threading
import time
from pathlib import Path
from uuid import uuid4

from local_state import local_state_db_path

_lock = threading.Lock()
MAX_BYTES = 100 * 1024 * 1024
MAX_REQUESTS = 200


def archive_dir() -> Path:
    return local_state_db_path().parent / "brickognize_uploads"


def save_request(piece_uuid: str, label: str, images: list[bytes]) -> Path:
    path = archive_dir() / str(uuid4())
    path.mkdir(parents=True)
    for i, data in enumerate(images):
        (path / f"image_{i}.jpg").write_bytes(data)
    manifest = path / "request.tmp"
    manifest.write_text(json.dumps({
        "id": path.name, "piece_uuid": piece_uuid, "label": label,
        "created_at": time.time(), "n_images": len(images),
    }), encoding="utf-8")
    manifest.replace(path / "request.json")
    return path


def save_response(path: Path, data: bytes, status: int) -> None:
    with _lock:
        (path / "response.json").write_bytes(data)
        (path / "status.txt").write_text(str(status), encoding="utf-8")
    prune()


def prune() -> None:
    with _lock:
        # Leave in-flight requests alone; also expire abandoned requests after a crash.
        paths = sorted(
            (p for p in archive_dir().iterdir()
             if (p / "status.txt").exists() or p.stat().st_mtime < time.time() - 600),
            key=lambda p: p.stat().st_mtime, reverse=True,
        )
        total = 0
        for i, path in enumerate(paths):
            total += sum(p.stat().st_size for p in path.iterdir())
            if i >= MAX_REQUESTS or total > MAX_BYTES:
                shutil.rmtree(path)


def list_requests(piece_uuid: str) -> list[dict]:
    with _lock:
        requests = []
        for manifest in archive_dir().glob("*/request.json"):
            entry = json.loads(manifest.read_text(encoding="utf-8"))
            if entry["piece_uuid"] == piece_uuid:
                status = manifest.parent / "status.txt"
                entry["status"] = int(status.read_text()) if status.exists() else None
                requests.append(entry)
        return sorted(requests, key=lambda r: r["created_at"])
