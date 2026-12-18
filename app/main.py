import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.bot import webhook
from app.dashboard import routes as dashboard
from app.config import env

REQUIRED = [
    "DATABASE_URL",
    "ALLOWED_NUMBERS",
    "WHATSAPP_TOKEN",
    "WHATSAPP_PHONE_ID",
    "WHATSAPP_APP_SECRET",
    "WHATSAPP_VERIFY_TOKEN",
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
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(webhook.router)
app.include_router(dashboard.router)


@app.get("/health")
def health() -> dict:
    return {"ok": True}
