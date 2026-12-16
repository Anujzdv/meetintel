"""Structured application logs with an allowlist of request fields."""

import datetime
import json
import logging
import sys


class JsonFormatter(logging.Formatter):
    def format(self, record):
        event = {
            "time": datetime.datetime.fromtimestamp(record.created, datetime.timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name in ("request_id", "method", "status", "duration_ms"):
            if hasattr(record, name):
                event[name] = getattr(record, name)
        return json.dumps(event, ensure_ascii=True)


def configure_logging():
    logger = logging.getLogger("meetintel")
    if not any(getattr(handler, "_meetintel_json", False) for handler in logger.handlers):
        handler = logging.StreamHandler(sys.__stderr__)
        handler._meetintel_json = True
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
