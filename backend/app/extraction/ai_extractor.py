"""Offline AI extractor contracts and factory (zero external LLM APIs).

Phase 4 extends `build_ai_extractor` and introduces `LineExtractor` adapters
backed by self-hosted local ONNX/CRF model bundles from `MODEL_BUNDLE_DIR`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Protocol

from pydantic import ValidationError

from app.core.config import Settings
from app.extraction.ai_schemas import (
    PROMPT_VERSION,
    AIExtractionCallResult,
    AIExtractionPayload,
)


def _parse_output_text(
    raw_text: str | None,
) -> tuple[AIExtractionPayload | None, str | None, str | None]:
    if not raw_text or not raw_text.strip():
        return None, "EMPTY_RESPONSE", "Model returned empty output text."
    try:
        parsed_json = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return None, "INVALID_JSON", f"Malformed JSON from model: {exc.msg}"
    try:
        payload = AIExtractionPayload.model_validate(parsed_json)
    except ValidationError as exc:
        return (
            None,
            "SCHEMA_VALIDATION_ERROR",
            f"Schema validation failed ({exc.error_count()} errors)",
        )
    return payload, None, None


def _is_transient_error(exc: Exception) -> tuple[bool, str]:
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status_code == 429:
        return True, "rate_limited"
    if status_code in {500, 502, 503, 504}:
        return True, "api_error"
    name = type(exc).__name__.lower()
    if isinstance(exc, TimeoutError) or "timeout" in name:
        return True, "timeout"
    if "429" in str(exc) or "resource_exhausted" in str(exc).lower():
        return True, "rate_limited"
    return False, "api_error"


class AIExtractor(Protocol):
    model_name: str
    is_real: bool

    def extract(self, request_fr: str) -> AIExtractionCallResult: ...


class DisabledAIExtractor:
    """Fail-closed extractor used when `AI_MODE=off` or no bundle is configured."""

    model_name: str = "none"
    is_real: bool = False

    def extract(self, request_fr: str) -> AIExtractionCallResult:
        return AIExtractionCallResult(
            status="disabled",
            model=None,
            prompt_version=PROMPT_VERSION,
            is_real_call=False,
        )


class MockAIExtractor:
    """Deterministic offline extractor for tests and mock Config C runs."""

    is_real: bool = False

    def __init__(
        self,
        handler: Callable[[str], str | AIExtractionPayload] | None = None,
        *,
        model_name: str = "mock-local",
        max_retries: int = 1,
        max_calls: int = 50,
    ) -> None:
        self._handler = handler or (lambda _text: AIExtractionPayload())
        self.model_name = model_name
        self.max_retries = max_retries
        self.max_calls = max_calls
        self.calls_made = 0

    def extract(self, request_fr: str) -> AIExtractionCallResult:
        if self.calls_made >= self.max_calls:
            return AIExtractionCallResult(
                status="budget_exceeded",
                model=self.model_name,
                prompt_version=PROMPT_VERSION,
                is_real_call=False,
                error_code="BUDGET_EXCEEDED",
                error_message=f"Exceeded max_calls={self.max_calls}",
            )

        t0 = time.perf_counter()
        last_exc: Exception | None = None
        last_status = "api_error"
        attempts = self.max_retries + 1

        for attempt in range(attempts):
            self.calls_made += 1
            try:
                raw = self._handler(request_fr)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                if isinstance(raw, AIExtractionPayload):
                    return AIExtractionCallResult(
                        status="ok",
                        payload=raw,
                        model=self.model_name,
                        prompt_version=PROMPT_VERSION,
                        is_real_call=False,
                        latency_ms=elapsed_ms,
                    )
                payload, err_code, err_msg = _parse_output_text(raw)
                if payload is not None:
                    return AIExtractionCallResult(
                        status="ok",
                        payload=payload,
                        model=self.model_name,
                        prompt_version=PROMPT_VERSION,
                        is_real_call=False,
                        latency_ms=elapsed_ms,
                    )
                call_status = "invalid_json" if err_code == "INVALID_JSON" else "schema_error"
                return AIExtractionCallResult(
                    status=call_status,
                    model=self.model_name,
                    prompt_version=PROMPT_VERSION,
                    is_real_call=False,
                    latency_ms=elapsed_ms,
                    error_code=err_code,
                    error_message=err_msg,
                )
            except Exception as exc:
                last_exc = exc
                transient, last_status = _is_transient_error(exc)
                if not transient or attempt + 1 >= attempts:
                    break

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return AIExtractionCallResult(
            status=last_status,  # type: ignore[arg-type]
            model=self.model_name,
            prompt_version=PROMPT_VERSION,
            is_real_call=False,
            latency_ms=elapsed_ms,
            error_code=type(last_exc).__name__ if last_exc else "UNKNOWN_ERROR",
            error_message=str(last_exc)[:300] if last_exc else "Unknown error",
        )


def build_ai_extractor(settings: Settings) -> AIExtractor:
    """Instantiate the configured offline/local AI extractor."""
    if settings.ai_mode == "mock":
        return MockAIExtractor(
            max_retries=settings.ai_max_retries,
            max_calls=settings.ai_max_calls_per_run,
        )
    # `ai_mode == "local"` will load ONNX/CRF bundles via ModelRegistry in Phase 4.
    return DisabledAIExtractor()
