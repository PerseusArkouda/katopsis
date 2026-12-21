"""Compatibility shim re-exporting katopsis.benchmark.runners."""

from katopsis.benchmark.runners import (
    SYSTEM_PROMPT,
    AgyCliRunner,
    AnthropicRunner,
    BaseRunner,
    ClaudeCliRunner,
    CodexCliRunner,
    GeminiRunner,
    MockRunner,
    OpenAIRunner,
    RunnerResult,
    build_runner,
    list_provider_models,
)

__all__ = [
    "SYSTEM_PROMPT",
    "AgyCliRunner",
    "AnthropicRunner",
    "BaseRunner",
    "ClaudeCliRunner",
    "CodexCliRunner",
    "GeminiRunner",
    "MockRunner",
    "OpenAIRunner",
    "RunnerResult",
    "build_runner",
    "list_provider_models",
]
