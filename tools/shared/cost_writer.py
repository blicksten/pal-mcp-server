"""Optional provider-usage JSONL writer for downstream cost accounting.

PAL writes token counts only, never prompt or response content. Monetary cost
stays zero because pricing belongs to the log consumer and changes over time.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("pal.cost_writer")
COST_LOG_PATH_ENV = "PAL_COST_LOG_PATH"


def _token_count(value: Any) -> int:
    """Return a non-negative integer token count from provider metadata."""
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _configured_path() -> Path | None:
    raw_path = os.environ.get(COST_LOG_PATH_ENV, "").strip()
    if not raw_path:
        return None
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        logger.warning("%s must be an absolute path; usage export disabled", COST_LOG_PATH_ENV)
        return None
    return path


def log_pal_cost(
    *,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    total_tokens: int = 0,
    duration_ms: int = 0,
    tool_name: str = "",
    provider: str = "",
    pipeline_id: str = "",
    step_number: int = 0,
    gate_type: str = "",
    verdict: str = "",
) -> None:
    """Append one usage event when PAL_COST_LOG_PATH is set.

    Empty context fields let downstream consumers enrich the event with
    pipeline or gate metadata. Logging never changes tool execution.
    """
    cost_file = _configured_path()
    if cost_file is None:
        return

    try:
        input_count = _token_count(input_tokens)
        output_count = _token_count(output_tokens)
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "pipeline_id": pipeline_id,
            "step_number": _token_count(step_number),
            "gate_type": gate_type,
            "model": model,
            "provider": provider,
            "input_tokens": input_count,
            "output_tokens": output_count,
            "total_tokens": _token_count(total_tokens) or input_count + output_count,
            "estimated_cost_usd": 0.0,
            "duration_ms": _token_count(duration_ms),
            "verdict": verdict,
            "source": "pal",
            "tool_name": tool_name,
        }
        cost_file.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
        fd = os.open(str(cost_file), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:
        logger.warning("Failed to write PAL cost event", exc_info=True)


def log_model_response_cost(model_response: Any, *, tool_name: str, duration_ms: int = 0) -> None:
    """Record usage from a provider-neutral ModelResponse-like object."""
    usage = getattr(model_response, "usage", None)
    if not isinstance(usage, Mapping) or not usage:
        return
    provider = getattr(model_response, "provider", "")
    log_pal_cost(
        model=str(getattr(model_response, "model_name", "") or ""),
        provider=str(getattr(provider, "value", provider) or ""),
        input_tokens=usage.get("input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
        total_tokens=usage.get("total_tokens", 0),
        duration_ms=duration_ms,
        tool_name=tool_name,
    )
