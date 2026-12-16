import concurrent.futures
import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.weasyprint_service_application import setup_logging


@pytest.fixture(autouse=True)
def cleanup_handlers():
    """Clean up logging handlers before and after each test."""
    # Clean up before test
    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        handler.close()
        root_logger.removeHandler(handler)

    yield

    # Clean up after test
    for handler in root_logger.handlers[:]:
        handler.flush()
        handler.close()
        root_logger.removeHandler(handler)


@pytest.fixture
def log_dir(tmp_path):
    """Create a temporary log directory for testing."""
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    os.environ["LOG_DIR"] = str(log_dir)
    yield log_dir
    if "LOG_DIR" in os.environ:
        del os.environ["LOG_DIR"]


def wait_for_log_file(log_dir: Path, timeout: float = 1.0) -> Path:
    """Wait for log file to appear and be non-empty."""
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            log_file = next(log_dir.glob("weasyprint-service_*.log"))
            if log_file.stat().st_size > 0:
                return log_file
        except StopIteration, FileNotFoundError:
            pass
        time.sleep(0.1)
    raise TimeoutError("Log file not found or empty within timeout")


def test_log_file_creation(log_dir):
    """Test that log file is created in the correct directory."""
    log_file = setup_logging()
    assert log_file.exists()
    assert log_file.parent == log_dir
    assert log_file.name.startswith("weasyprint-service_")
    assert log_file.name.endswith(".log")


def test_log_level_from_env(log_dir):
    """Test that log level is correctly set from environment variable."""
    os.environ["LOG_LEVEL"] = "DEBUG"
    setup_logging()
    assert logging.getLogger().getEffectiveLevel() == logging.DEBUG
    del os.environ["LOG_LEVEL"]


def test_log_message_format(log_dir):
    """Test that log messages are formatted correctly."""
    log_file = setup_logging()
    test_message = "Test log message"
    logging.info(test_message)

    # Ensure handlers are flushed
    for handler in logging.getLogger().handlers:
        handler.flush()

    # Read log content
    log_content = log_file.read_text()
    assert test_message in log_content

    # Check format: timestamp - logger name - log level - message
    log_lines = log_content.splitlines()
    for line in log_lines:
        if test_message in line:
            parts = line.split(" - ")
            assert len(parts) == 4
            assert "root" in parts[1]
            assert "INFO" in parts[2]
            assert test_message in parts[3]


def test_multiple_log_messages(log_dir):
    """Test that multiple log messages are written correctly."""
    log_file = setup_logging()
    messages = [
        (logging.DEBUG, "Debug message"),
        (logging.INFO, "Info message"),
        (logging.WARNING, "Warning message"),
        (logging.ERROR, "Error message"),
        (logging.CRITICAL, "Critical message"),
    ]

    # Write messages
    for level, msg in messages:
        logging.log(level, msg)

    # Ensure handlers are flushed
    for handler in logging.getLogger().handlers:
        handler.flush()

    # Read log content
    log_content = log_file.read_text()

    # Verify each message at INFO or above is present
    for level, msg in messages:
        if level >= logging.INFO:  # Default level is INFO
            assert msg in log_content, f"Message '{msg}' not found in log"


def test_concurrent_logging(log_dir):
    """Test that logging works correctly with concurrent writes."""
    log_file = setup_logging()
    message_count = 100

    def write_log(i):
        logging.info(f"Concurrent message {i}")

    # Write logs concurrently
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(write_log, range(message_count)))  # Force completion

    # Ensure handlers are flushed
    for handler in logging.getLogger().handlers:
        handler.flush()

    # Read log content
    log_content = log_file.read_text()

    # Verify all messages were written
    for i in range(message_count):
        assert f"Concurrent message {i}" in log_content


def test_invalid_log_level(log_dir):
    """Test that invalid log level defaults to INFO."""
    os.environ["LOG_LEVEL"] = "INVALID"
    setup_logging()
    assert logging.getLogger().getEffectiveLevel() == logging.INFO
    del os.environ["LOG_LEVEL"]


def test_uvicorn_loggers_reach_the_root_handlers(log_dir):
    """uvicorn writes through the root logger, so its messages land in the log file."""
    log_file = setup_logging()

    uvicorn_logger = logging.getLogger("uvicorn.error")
    assert uvicorn_logger.handlers == []
    assert uvicorn_logger.propagate is True
    assert uvicorn_logger.level == logging.INFO

    uvicorn_logger.info("Started server process [1]")
    for handler in logging.getLogger().handlers:
        handler.flush()

    assert "Started server process [1]" in log_file.read_text(encoding="utf-8")


def test_access_logging_is_off_above_debug(log_dir):
    """Per-request lines stay out of the log: the healthcheck and Prometheus poll constantly."""
    setup_logging()

    access_logger = logging.getLogger("uvicorn.access")
    assert access_logger.handlers == []
    assert access_logger.propagate is False


def test_access_logging_follows_debug_level(log_dir):
    """DEBUG asks for everything, so the per-request lines are let through."""
    os.environ["LOG_LEVEL"] = "DEBUG"
    try:
        setup_logging()
    finally:
        del os.environ["LOG_LEVEL"]

    assert logging.getLogger("uvicorn.access").propagate is True


def _log_lines(log_file: Path) -> list[str]:
    for handler in logging.getLogger().handlers:
        handler.flush()
    return log_file.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def log_format(monkeypatch):
    """Set LOG_FORMAT for one test."""

    def set_format(value: str) -> None:
        monkeypatch.setenv("LOG_FORMAT", value)

    return set_format


def test_json_log_format_writes_one_object_per_line(log_dir, log_format):
    """With LOG_FORMAT=json every line of the log file is a JSON object with the four fields."""
    log_format("json")
    log_file = setup_logging()
    logging.getLogger("app.test").info("Größe %d", 3)

    entries = [json.loads(line) for line in _log_lines(log_file)]
    entry = entries[-1]
    assert set(entry) == {"timestamp", "level", "logger", "message"}
    assert entry["level"] == "INFO"
    assert entry["logger"] == "app.test"
    assert entry["message"] == "Größe 3"
    assert datetime.fromisoformat(entry["timestamp"]).utcoffset() == timedelta(0)
    assert entries[0]["message"].startswith("Logging initialized")


def test_json_log_format_escapes_non_ascii(log_dir, log_format):
    """The JSON lines are ASCII, whatever the console encoding."""
    log_format("json")
    log_file = setup_logging()
    logging.getLogger("app.test").info("Größe")
    assert _log_lines(log_file)[-1].isascii()


def test_json_log_format_keeps_a_traceback_in_one_line(log_dir, log_format):
    """An exception goes into the exception field of the same line."""
    log_format("JSON")
    log_file = setup_logging()
    try:
        raise ValueError("broken")  # noqa: TRY301 - the test needs a traceback
    except ValueError:
        logging.getLogger("app.test").exception("Conversion failed")

    entry = json.loads(_log_lines(log_file)[-1])
    assert entry["message"] == "Conversion failed"
    assert entry["level"] == "ERROR"
    assert entry["exception"].startswith("Traceback")
    assert "ValueError: broken" in entry["exception"]


def test_json_log_format_keeps_the_stack(log_dir, log_format):
    """A stack logged with stack_info goes into the stack_info field."""
    log_format("json")
    log_file = setup_logging()
    logging.getLogger("app.test").warning("Here", stack_info=True)
    assert json.loads(_log_lines(log_file)[-1])["stack_info"].startswith("Stack (most recent call last)")


def test_json_log_format_covers_uvicorn(log_dir, log_format):
    """The messages uvicorn writes itself come out as JSON as well."""
    log_format("json")
    log_file = setup_logging()
    logging.getLogger("uvicorn.error").info("Started server process")
    entry = json.loads(_log_lines(log_file)[-1])
    assert entry["logger"] == "uvicorn.error"
    assert entry["message"] == "Started server process"


def test_text_log_format_is_the_default(log_dir, monkeypatch):
    """Without LOG_FORMAT, and with LOG_FORMAT=text, the format stays text."""
    monkeypatch.delenv("LOG_FORMAT", raising=False)
    log_file = setup_logging()
    assert _log_lines(log_file)[0].split(" - ")[1:3] == ["root", "INFO"]

    monkeypatch.setenv("LOG_FORMAT", "text")
    log_file = setup_logging()
    lines = _log_lines(log_file)
    assert all(" - root - " in line for line in lines)
    assert not any("LOG_FORMAT" in line for line in lines)


def test_unknown_log_format_falls_back_to_text_with_a_warning(log_dir, log_format):
    """An unknown LOG_FORMAT logs a warning and keeps the text format."""
    log_format("xml")
    log_file = setup_logging()
    lines = _log_lines(log_file)
    assert lines[-1].split(" - ")[2:] == ["WARNING", "Unknown LOG_FORMAT 'xml', using 'text'"]
