import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.bot import webhook
from app.dashboard import routes as dashboard
from app.config import env

REQUIRED = [
    "DATABASE_URL",
    "ALLOWED_NUMBERS",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "BASE_URL",
    "SESSION_SECRET",
]


class HideLoginToken(logging.Filter):
    """Blank the one-time token in access-log lines: logs must never hold a working login link."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) > 2 and isinstance(args[2], str) and args[2].startswith("/login?"):
            record.args = (*args[:2], "/login?t=…", *args[3:])
        return True


logging.getLogger("uvicorn.access").addFilter(HideLoginToken())


@asynccontextmanager
async def lifespan(app: FastAPI):
    for name in REQUIRED:
        env(name)  # fail at startup, not on the first message
    webhook.check_config()
    yield


class Fonts(StaticFiles):
    """Kept by the browser for a year without asking again. Give a changed font a new file name."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(webhook.router)
app.include_router(dashboard.router)
app.mount("/static", Fonts(directory=Path(__file__).parent / "dashboard" / "static"))  # fonts only: no login


@app.get("/health")
def health() -> dict:
    return {"ok": True}
