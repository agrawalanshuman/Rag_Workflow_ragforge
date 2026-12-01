from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ragforge.api.documents import router as documents
from ragforge.api.provider_keys import router as provider_keys
from ragforge.api.query import router as questions
from ragforge.core.logging import RequestLogMiddleware, configure_logging
from ragforge.core.provider_keys import ProviderKeyError
from ragforge.db.session import engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    yield


app = FastAPI(title="ragforge", version="0.1.0", lifespan=lifespan)
app.add_middleware(RequestLogMiddleware)
app.include_router(documents)
app.include_router(questions)
app.include_router(provider_keys)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> Response:
    if request.url.path.rstrip("/").startswith("/v1/provider-keys"):
        # Validation diagnostics can contain the raw body, including malformed keys.
        return JSONResponse({"detail": "Invalid provider or key payload"}, status_code=422)
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(ProviderKeyError)
async def key_store_error(request: Request, exc: ProviderKeyError) -> Response:
    return JSONResponse({"detail": "Provider key storage unavailable"}, status_code=503)


@app.get("/healthz")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
def ready() -> dict[str, str]:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM jobs LIMIT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Database or migrations unavailable") from exc
    return {"status": "ready"}


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
