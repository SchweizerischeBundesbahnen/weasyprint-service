import argparse
import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

import uvicorn

from app import weasyprint_controller
from app.auth import get_api_keys
from app.constants import get_bool_env
from app.external_resources import load_policy
from app.tls import API_TLS_PREFIX, METRICS_TLS_PREFIX, get_scheme, get_tls_options, load_tls_options

logger = logging.getLogger(__name__)

# Graceful shutdown bounds, in seconds
DEFAULT_GRACEFUL_SHUTDOWN_TIMEOUT = 30
MIN_GRACEFUL_SHUTDOWN_TIMEOUT = 1
MAX_GRACEFUL_SHUTDOWN_TIMEOUT = 300

# Log formats selected by LOG_FORMAT
LOG_FORMAT_TEXT = "text"
LOG_FORMAT_JSON = "json"
TEXT_LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"


class JsonFormatter(logging.Formatter):
    """
    Format a log record as one JSON object on one line, for log collectors.

    The object has a UTC timestamp, the level, the logger name and the message. A traceback goes into
    ``exception`` and a stack into ``stack_info``, so a record stays one line. ``json.dumps`` escapes
    non-ASCII characters, so the output does not depend on the encoding of the console.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Return the record as a JSON object."""
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        elif record.exc_text:
            entry["exception"] = record.exc_text
        if record.stack_info:
            entry["stack_info"] = self.formatStack(record.stack_info)
        return json.dumps(entry, default=str)


def get_log_formatter() -> tuple[logging.Formatter, str | None]:
    """
    Build the formatter selected by the LOG_FORMAT variable: ``text`` (default) or ``json``, case-insensitive.

    Returns:
        The formatter, and a warning to log once the handlers exist when the value is unknown and falls back to text.
    """
    value = os.getenv("LOG_FORMAT", LOG_FORMAT_TEXT).strip().lower()
    if value == LOG_FORMAT_JSON:
        return JsonFormatter(), None
    warning = None if value in {"", LOG_FORMAT_TEXT} else f"Unknown LOG_FORMAT '{value}', using '{LOG_FORMAT_TEXT}'"
    return logging.Formatter(TEXT_LOG_FORMAT), warning


def get_graceful_shutdown_timeout() -> int:
    """
    Read the graceful shutdown timeout from the GRACEFUL_SHUTDOWN_TIMEOUT variable.

    On SIGTERM uvicorn stops accepting requests and waits for the running ones to
    finish. This timeout bounds that wait, so a stuck conversion cannot hold the
    container open until Docker sends SIGKILL.

    Returns:
        Timeout in seconds (default: 30). An invalid or out of range value falls back to the default.
    """
    value = os.getenv("GRACEFUL_SHUTDOWN_TIMEOUT", str(DEFAULT_GRACEFUL_SHUTDOWN_TIMEOUT))
    try:
        timeout = int(value)
        if not (MIN_GRACEFUL_SHUTDOWN_TIMEOUT <= timeout <= MAX_GRACEFUL_SHUTDOWN_TIMEOUT):
            logger.warning(
                "GRACEFUL_SHUTDOWN_TIMEOUT must be between %d and %d, using default: %d",
                MIN_GRACEFUL_SHUTDOWN_TIMEOUT,
                MAX_GRACEFUL_SHUTDOWN_TIMEOUT,
                DEFAULT_GRACEFUL_SHUTDOWN_TIMEOUT,
            )
            return DEFAULT_GRACEFUL_SHUTDOWN_TIMEOUT
    except ValueError:
        logger.warning("Invalid GRACEFUL_SHUTDOWN_TIMEOUT value '%s', using default: %d", value, DEFAULT_GRACEFUL_SHUTDOWN_TIMEOUT)
        return DEFAULT_GRACEFUL_SHUTDOWN_TIMEOUT
    else:
        return timeout


def configure_uvicorn_logging(level: int) -> None:
    """
    Route the messages uvicorn writes itself through the handlers of the root logger.

    uvicorn ships a logging configuration which gives its loggers a handler of their
    own and stops them from propagating. Two problems follow: the messages never reach
    the log file, and the level is global, so the metrics server sets the level of the
    main server as well. Both servers are started with ``log_config=None``, which leaves
    the loggers to this function.

    Access logging stays off below DEBUG. The Docker healthcheck calls /health every 5
    seconds and Prometheus scrapes /metrics, so a line per request buries the rest.

    Args:
        level: The level configured through LOG_LEVEL.
    """
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.asgi"):
        uvicorn_logger = logging.getLogger(logger_name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
        uvicorn_logger.setLevel(level)

    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.setLevel(level)
    access_logger.propagate = level <= logging.DEBUG


def setup_logging() -> Path:
    """
    Configure logging for the WeasyPrint service with both file and console output.

    The function:
    - Sets log level from LOG_LEVEL environment variable (defaults to INFO)
    - Creates timestamped log files in /opt/weasyprint/logs directory
    - Configures both file and console logging handlers
    - Uses the format of LOG_FORMAT: text (timestamp - logger name - log level - message) or json (one object per line)

    The log files are not rotated and a new file is created on each service start.

    Returns:
        Path: The path to the created log file
    """
    # Clean up any existing handlers
    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        handler.close()
        root_logger.removeHandler(handler)

    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    # Use LOG_DIR environment variable if set, otherwise use default
    log_dir = Path(os.getenv("LOG_DIR", "/opt/weasyprint/logs"))
    log_dir.mkdir(parents=True, exist_ok=True)

    # Create log filename with timestamp
    current_time = datetime.now(tz=UTC).strftime("%Y-%m-%d_%H-%M-%S")
    log_file = log_dir / f"weasyprint-service_{current_time}.log"

    # Configure logging format
    formatter, format_warning = get_log_formatter()

    # Configure file handler (no rotation)
    file_handler = logging.FileHandler(
        log_file,
        encoding="utf-8",
        delay=False,  # Create file immediately
    )
    file_handler.setFormatter(formatter)

    # Configure console handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    # Setup root logger
    configured_level = getattr(logging, log_level, logging.INFO)  # Default to INFO if invalid
    root_logger.setLevel(configured_level)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)

    # Explicitly set logging level for third-party libraries that have their own loggers
    # This ensures they respect the LOG_LEVEL environment variable
    # Note: Setting level on parent logger affects all child loggers
    for logger_name in ["fontTools", "fontTools.subset", "fontTools.ttLib", "weasyprint", "PIL"]:
        logging.getLogger(logger_name).setLevel(configured_level)

    configure_uvicorn_logging(configured_level)

    # Force immediate file creation
    root_logger.info(f"Logging initialized with level: {log_level}")
    root_logger.info(f"Log file: {log_file}")
    if format_warning:
        root_logger.warning(format_warning)

    # Ensure everything is written
    for handler in root_logger.handlers:
        handler.flush()

    return log_file  # Return log file path for testing


def start_server(port: int) -> None:
    # uvicorn installs its own SIGTERM and SIGINT handlers. Both stop the server
    # gracefully and run the lifespan shutdown, which closes the metrics server and
    # the PDF rendering pool.
    # log_config=None keeps uvicorn from applying its own logging configuration, which
    # would take its messages out of the log file. See configure_uvicorn_logging.
    uvicorn.run(
        app=weasyprint_controller.app,
        host="",
        port=port,
        timeout_graceful_shutdown=get_graceful_shutdown_timeout(),
        log_config=None,
        **load_tls_options(),
    )


def main() -> None:
    """
    Main entry point for the WeasyPrint service.

    Parses command line arguments, initializes logging, and starts the server.
    The service port can be specified via command line argument (defaults to 9080).
    The metrics port can be specified via command line argument (defaults to 9180).
    """
    parser = argparse.ArgumentParser(description="Weasyprint service")
    parser.add_argument("--port", default=9080, type=int, required=False, help="Service port")
    parser.add_argument("--metrics-port", default=9180, type=int, required=False, help="Metrics server port (0 to disable)")
    args = parser.parse_args()

    # Set metrics port environment variable if provided via CLI
    if args.metrics_port == 0:
        os.environ["METRICS_SERVER_ENABLED"] = "false"
    else:
        os.environ["METRICS_PORT"] = str(args.metrics_port)

    setup_logging()
    logger.info("Weasyprint service listening port: %d", args.port)

    # Read the TLS configuration before the server starts, so a broken one is
    # reported here instead of deep inside uvicorn.
    logger.info("Weasyprint service scheme: %s", get_scheme(get_tls_options(API_TLS_PREFIX)))

    # Read the resource policy here as well: a malformed origin stops the start
    # rather than every conversion which reaches for a resource.
    load_policy()

    api_keys = get_api_keys()
    if api_keys:
        logger.info("API key authentication enabled for conversion endpoints (%d key(s) configured)", len(api_keys))
    else:
        logger.info("API key authentication disabled")

    if get_bool_env("METRICS_SERVER_ENABLED", default=True):
        logger.info("Metrics server listening port: %s", os.environ.get("METRICS_PORT", "9180"))
        logger.info("Metrics server scheme: %s", get_scheme(get_tls_options(METRICS_TLS_PREFIX)))
    else:
        logger.info("Metrics server disabled")

    logger.info("Graceful shutdown timeout: %d seconds", get_graceful_shutdown_timeout())

    start_server(args.port)


if __name__ == "__main__":
    main()
