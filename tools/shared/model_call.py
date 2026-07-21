"""Shared asynchronous boundary for synchronous model-provider calls."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .cost_writer import log_model_response_cost

logger = logging.getLogger(__name__)


async def call_model(provider: Any, *, tool_name: str, **kwargs: Any) -> Any:
    """Run a provider call off-loop and record its reported usage once."""
    started = time.monotonic()
    response = await asyncio.to_thread(provider.generate_content, **kwargs)
    duration_ms = round((time.monotonic() - started) * 1000)
    try:
        log_model_response_cost(response, tool_name=tool_name, duration_ms=duration_ms)
    except Exception:
        logger.warning("Failed to record provider usage", exc_info=True)
    return response
