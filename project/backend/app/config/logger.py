"""Structured logging with structlog.

Application logs and the standard logging module (Uvicorn, libraries) share one format,
written to stdout: readable lines in development, one JSON object per line in production.

Content rule: prompts, transcriptions and replies are written only when APP_ENV is
development and LOG_LEVEL is DEBUG. To follow it, log them only under CONTENT_KEYS, which
are removed otherwise. Never put them in the event name or under another key.
"""

import logging
import sys
import traceback

import structlog

from app.config.server import get_server_settings

# Fields that hold client content: what the client sent, what the model replied, and error
# messages, which can quote either of them
CONTENT_KEYS = frozenset({"system_prompt", "messages", "reply", "error_detail"})

# LiteLLM's loggers. They come with their own plain-text handlers, which are removed so
# each record is written once, in the app's format.
LITELLM_LOGGERS = ("LiteLLM", "LiteLLM Router", "LiteLLM Proxy")

# These libraries can log request bodies, URLs or headers below WARNING, prompts included.
# They are held at WARNING in every environment, whatever LOG_LEVEL or the libraries' own
# variables (OPENAI_LOG, LITELLM_LOG) say.
RESTRICTED_LOGGERS = (
    "openai",
    "httpx",
    "httpx2",
    "httpcore",
    "httpcore2",
    *LITELLM_LOGGERS,
)

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def drop_content(logger, method_name, event_dict):
    """Remove client content unless the settings allow it."""
    if CONTENT_KEYS.intersection(event_dict) and not get_server_settings().log_content:
        for key in CONTENT_KEYS:
            event_dict.pop(key, None)
    return event_dict


def safe_exception(logger, method_name, event_dict):
    """Replace exc_info with the exception types and the stack locations.

    Exception messages can quote client content, so the full traceback is written only
    when content is allowed. Local variables are never included.
    """
    exc_info = event_dict.pop("exc_info", None)
    if not exc_info:
        return event_dict
    if isinstance(exc_info, BaseException):
        exc = exc_info
    elif isinstance(exc_info, tuple):
        exc = exc_info[1]
    else:
        exc = sys.exc_info()[1]
    if exc is None:
        return event_dict

    event_dict["error_type"] = type(exc).__name__
    if get_server_settings().log_content:
        event_dict["exception"] = "".join(traceback.format_exception(exc))
        return event_dict

    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    # Oldest cause first, like a normal traceback
    event_dict["exception"] = [
        {
            "type": type(item).__name__,
            "frames": [
                f"{frame.filename}:{frame.lineno} in {frame.name}"
                for frame in traceback.extract_tb(item.__traceback__)
            ],
        }
        for item in reversed(chain)
    ]
    return event_dict


# Applied to every record, from structlog and from the standard logging module
SHARED_PROCESSORS = [
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_log_level,
    structlog.stdlib.add_logger_name,
    structlog.processors.TimeStamper(fmt="iso", utc=True, key="timestamp"),
    safe_exception,
    drop_content,
]

# Configured on import, so loggers hand records to the standard logging module even before
# configure_logging() runs, and content is already filtered
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        *SHARED_PROCESSORS,
        structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
    ],
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=False,
)


class _AppHandler(logging.StreamHandler):
    """The handler added by configure_logging, so a second call can replace it."""


def _allow_record(record: logging.LogRecord) -> bool:
    # Also checked on the handler, in case a library's logger level is lowered later
    restricted = record.name.split(".")[0] in RESTRICTED_LOGGERS
    return not restricted or record.levelno >= logging.WARNING


def build_formatter() -> structlog.stdlib.ProcessorFormatter:
    if get_server_settings().APP_ENV == "development":
        renderers = [structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty())]
    else:
        renderers = [structlog.processors.JSONRenderer()]
    return structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=SHARED_PROCESSORS,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            *renderers,
        ],
    )


def configure_logging() -> None:
    """Send all logs to stdout in one format, at LOG_LEVEL. Safe to call again."""
    level = logging.getLevelNamesMapping()[get_server_settings().LOG_LEVEL]

    handler = _AppHandler(sys.stdout)
    handler.setFormatter(build_formatter())
    handler.addFilter(_allow_record)
    root = logging.getLogger()
    for existing in [h for h in root.handlers if isinstance(h, _AppHandler)]:
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)

    for name in RESTRICTED_LOGGERS:
        logging.getLogger(name).setLevel(max(level, logging.WARNING))

    for name in LITELLM_LOGGERS:
        logging.getLogger(name).handlers.clear()

    # Uvicorn has its own handlers; remove them so its logs use the same format
    for name in UVICORN_LOGGERS:
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    # RequestContextMiddleware logs request_completed in place of the access log
    logging.getLogger("uvicorn.access").propagate = False


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.stdlib.get_logger(name)
