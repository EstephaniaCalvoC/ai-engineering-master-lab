from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.config import get_auth_settings, get_server_settings
from app.config.logger import configure_logging, get_logger
from app.config.tracing import configure_tracing, shutdown_tracing
from app.middleware.request_context import RequestContextMiddleware

settings = get_server_settings()
configure_logging()
logger = get_logger(__name__)

# Register Arize tracing and OpenInference instrumentors before importing routers,
# since app.services.estimation builds the LLM client on first use (at startup, below).
configure_tracing()

from app.routers import estimation, sessions
from app.services import estimation as estimation_service


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Fail at startup, not on the first request, when the API key is missing or weak
    get_auth_settings()
    # Build the LLM adapters, caches and price catalog now, so invalid settings or a
    # missing price file stop the app at startup instead of on the first request
    _ = estimation_service.llm
    yield
    shutdown_tracing()


app = FastAPI(
    title="AI Software Development Estimator",
    description="Software estimation system with CAG Architecture",
    version="0.1.0",
    lifespan=lifespan,
    # The container healthcheck calls /health every 30s, which would bury the real traces
    telemetry={"exclude": lambda scope: scope["path"] == "/health"},
)

app.add_middleware(RequestContextMiddleware)

app.include_router(estimation.router)
app.include_router(sessions.router)


@app.get("/health")
async def health():
    return {"status": "healthy"}


if __name__ == "__main__":
    logger.info(
        "server_starting",
        host=settings.HOST,
        port=settings.PORT,
        app_env=settings.APP_ENV,
    )
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.APP_ENV == "development",
    )
