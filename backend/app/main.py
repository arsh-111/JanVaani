"""JanVaani API: the FastAPI app. Routes live in app/web/* (one router per area) over app/services/*."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import accounts, providers
from .config import settings
from .db import init_db
from .errors import DomainError
from .forms import default_form
from .services.live import LIVE, SESSIONS
from .services.records import AUDIO_DIR
from .web import auth, exports, forms, meta, records, webform, ws
from .web.auth import _login_fails, _otp_ip

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("JanVaani")


class _RedactQueryStrings(logging.Filter):
    """Server access logs never keep query strings: they can carry a login token (PDF links, older WebSocket
    clients) or spoken text (/api/tts). '/ws/session/abc?token=..' is logged as '/ws/session/abc?<redacted>'."""

    @staticmethod
    def clean(v: Any) -> Any:
        return v.split("?", 1)[0] + "?<redacted>" if isinstance(v, str) and "?" in v and "/" in v else v

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self.clean(a) for a in record.args)
        elif isinstance(record.msg, str) and "?" in record.msg and not record.args:
            record.msg = " ".join(self.clean(w) for w in record.msg.split(" "))
        return True


for _name in ("uvicorn.access", "uvicorn.error"):
    logging.getLogger(_name).addFilter(_RedactQueryStrings())


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    form = default_form()  # generated from the official PDF (python -m app.pdfform ingest)
    log.info("Form: %s (%d questions) from %s", form["version"], len(form["fields"]),
             form.get("source", {}).get("filename", "?"))
    log.info("JanVaani up: AI_MODE=%s STT=%s LLM=%s", settings.ai_mode, providers.stt_status(), providers.llm_status())
    yield


app = FastAPI(title="JanVaani API", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","), allow_methods=["*"],
                   allow_headers=["*"])


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):  # never crash the UI with a stack trace
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Internal error: {type(exc).__name__}"})


@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.detail})


@app.exception_handler(accounts.AccountError)
async def account_error(request: Request, exc: accounts.AccountError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": {"code": exc.code, **exc.info}})


for _router in (meta, forms, auth, webform, records, exports, ws):
    app.include_router(_router.router)

__all__ = ["app", "SESSIONS", "LIVE", "AUDIO_DIR", "_login_fails", "_otp_ip", "_RedactQueryStrings", "providers",
           "settings"]
