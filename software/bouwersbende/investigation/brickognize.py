"""Keeps the exact pictures sent to Brickognize and its full answer."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from . import recorder

logger = logging.getLogger(__name__)


def recorded(
    post: Callable[..., Any],
    *,
    piece_uuid: str | None,
    label: str | None,
    source_images: list[dict] | None = None,
) -> Callable[..., Any]:
    """``requests.post``, with the request and what came back written down. What
    it returns and raises stays the same."""

    def call(*args: Any, **kwargs: Any) -> Any:
        images = _images(kwargs.get("files"))
        started_at = time.time()
        response, error = None, None
        try:
            response = post(*args, **kwargs)
            if response.status_code >= 400:
                error = f"HTTP {response.status_code}"
            return response
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            try:
                recorder.enqueue_brickognize(
                    piece_uuid=piece_uuid,
                    label=label,
                    started_at=started_at,
                    ended_at=time.time(),
                    status_code=response.status_code if response is not None else None,
                    error=error,
                    images=images,
                    response=response.content if response is not None else None,
                    source_images=source_images,
                )
            except Exception:
                logger.exception("Recording a Brickognize request failed; sorting goes on")

    return call


def _images(files: Any) -> list[bytes]:
    images = []
    for part in files or []:
        try:
            content = part[1][1]
            images.append(content if isinstance(content, bytes) else content.getvalue())
        except Exception:
            continue
    return images
