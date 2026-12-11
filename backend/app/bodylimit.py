"""Reading a raw request body with a size cap: refused before it is read (Content-Length) or as soon as the bytes
received pass the cap, so an oversized upload never sits in memory or on disk."""
from __future__ import annotations

import os

from fastapi import HTTPException, Request

PDF_MAX_BYTES = 25 * 1024 * 1024  # a form PDF (pdfform.store checks the same limit again)
CLIP_MAX_BYTES = 12 * 1024 * 1024  # one extension phrase: ~6 min of 16 kHz 16-bit mono WAV
# Offline interview audio (16 kHz 16-bit mono PCM, ~1.9 MB a minute). The app uploads it in parts below this size.
AUDIO_MAX_BYTES = int(os.environ.get("AUDIO_UPLOAD_MAX_BYTES", str(16 * 1024 * 1024)))


def too_large(limit: int) -> HTTPException:
    return HTTPException(status_code=413, detail={"code": "too_large", "limit": limit,
                                                  "message": f"The file is larger than {limit // (1024 * 1024)} MB"})


async def read_body(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large(limit)
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise too_large(limit)
    return bytes(buf)
