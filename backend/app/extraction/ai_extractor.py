from __future__ import annotations

from app.core.config import Settings
from app.extraction.gemini_client import (
    AIExtractor,
    DisabledAIExtractor,
    GeminiExtractor,
    MockAIExtractor,
)


def build_ai_extractor(settings: Settings) -> AIExtractor:
    """Instantiate the configured AI extractor (never calls real API while AI_MODE != 'gemini')."""
    if settings.ai_mode == "gemini":
        api_key = settings.resolved_gemini_api_key()
        if not api_key:
            return DisabledAIExtractor()
        return GeminiExtractor(
            api_key=api_key,
            model_name=settings.gemini_model,
            timeout_seconds=settings.gemini_timeout_seconds,
            max_retries=settings.gemini_max_retries,
            max_calls=settings.gemini_max_calls_per_run,
            max_cost_usd=settings.gemini_max_cost_usd,
        )
    if settings.ai_mode == "mock":
        return MockAIExtractor(
            timeout_seconds=settings.gemini_timeout_seconds,
            max_retries=settings.gemini_max_retries,
            max_calls=settings.gemini_max_calls_per_run,
        )
    return DisabledAIExtractor()
