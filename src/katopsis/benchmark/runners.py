"""Zero-dependency API, CLI, and mock runners for paired A/B agent benchmarks."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from katopsis.benchmark.scoring import TaskSpec
from katopsis.benchmark.tools import TOOL_SCHEMAS, RepoToolkit
from katopsis.stack import _parse_toml_minimal


@dataclass
class RunnerResult:
    answer: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    total_tokens: int
    tool_calls: int
    turns: int
    llm_wall_ms: float
    error: str = ""
    resolved_model: str = ""


SYSTEM_PROMPT = (
    "You are a senior software engineer answering a codebase architecture question. "
    "Use the provided read-only tools to verify exact file paths, symbol names, and "
    "control flow before answering. Cite exact repository-relative POSIX file paths "
    "and exact symbol names in your final answer."
)


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    if seconds < 0:
        return 0.0
    return min(seconds, 60.0)


def _http_post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: int = 120,
    max_retries: int = 5,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[str, Any], float]:
    data = json.dumps(payload).encode("utf-8")
    retry_sleep_ms = 0.0
    for attempt in range(max_retries + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Cancelled")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8")), retry_sleep_ms
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code in {429, 503} and attempt < max_retries:
                retry_after = _parse_retry_after(exc.headers.get("Retry-After") if exc.headers else None)
                delay_s = retry_after if retry_after is not None else min(60.0, 2.0 ** (attempt + 1))
                if cancel_event is not None:
                    if cancel_event.wait(delay_s):
                        raise RuntimeError("Cancelled") from exc
                else:
                    time.sleep(delay_s)
                retry_sleep_ms += delay_s * 1000.0
                continue
            raise RuntimeError(f"HTTP {exc.code} from {url}: {body}") from exc
    raise RuntimeError(f"Exceeded max retries for {url}")


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def _probe_cli_version(bin_name: str, timeout: int = 5) -> str:
    """Return the first non-empty version line for a CLI executable, or '' on error/timeout."""
    executable = shutil.which(bin_name)
    if not executable:
        return ""
    try:
        proc = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if line:
            return line[:80]
    return ""


def _read_codex_config_defaults(config_path: Path | None = None) -> tuple[str, str]:
    """Read strictly model and model_reasoning_effort from ~/.codex/config.toml."""
    path = config_path if config_path is not None else (Path.home() / ".codex" / "config.toml")
    if not path.is_file():
        return "", ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", ""
    parsed = _parse_toml_minimal(text)
    if not isinstance(parsed, dict):
        return "", ""
    raw_model = parsed.get("model")
    raw_effort = parsed.get("model_reasoning_effort")
    model = raw_model.strip() if isinstance(raw_model, str) else ""
    effort = raw_effort.strip() if isinstance(raw_effort, str) else ""
    return model, effort


class BaseRunner(ABC):
    name: str
    model: str
    effort: str = ""
    cli_version: str = ""

    def get_runner_metadata(self) -> dict[str, str]:
        return {
            "model": self.model,
            "resolved_model": self.model,
            "effort": self.effort,
            "cli_version": self.cli_version,
        }

    @abstractmethod
    def run_task(
        self,
        prompt: str,
        toolkit: RepoToolkit,
        *,
        max_turns: int = 15,
        task: TaskSpec | None = None,
        has_map: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        """Execute a single prompt against the repo toolkit and return usage metrics."""


class OpenAIRunner(BaseRunner):
    """OpenAI-compatible Chat Completions runner with full read-only tool loop."""

    name = "openai"

    def __init__(self, model: str = "gpt-4o-mini", base_url: str = "", api_key: str = "") -> None:
        self.model = model or "gpt-4o-mini"
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self._api_key = api_key.strip()

    def run_task(
        self,
        prompt: str,
        toolkit: RepoToolkit,
        *,
        max_turns: int = 15,
        task: TaskSpec | None = None,
        has_map: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        del task, has_map
        api_key = self._api_key or os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY environment variable is not set")

        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"}
        tools = [{"type": "function", "function": schema} for schema in TOOL_SCHEMAS]
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]

        t0 = time.perf_counter()
        input_tokens = output_tokens = cached_tokens = tool_calls = turns = 0
        retry_sleep_ms = 0.0
        answer = ""
        error = ""
        resolved_model = ""

        try:
            for turns in range(1, max_turns + 1):
                if cancel_event is not None and cancel_event.is_set():
                    error = "Cancelled"
                    break
                resp, slept_ms = _http_post_json(
                    url,
                    headers,
                    {
                        "model": self.model,
                        "messages": messages,
                        "tools": tools,
                        "tool_choice": "auto",
                        "temperature": 0,
                    },
                    cancel_event=cancel_event,
                )
                retry_sleep_ms += slept_ms
                if not resolved_model and isinstance(resp.get("model"), str) and resp["model"].strip():
                    resolved_model = resp["model"].strip()
                usage = resp.get("usage") or {}
                input_tokens += int(usage.get("prompt_tokens", 0))
                output_tokens += int(usage.get("completion_tokens", 0))
                details = usage.get("prompt_tokens_details") or {}
                cached_tokens += int(details.get("cached_tokens", 0))

                message = (resp.get("choices") or [{}])[0].get("message") or {}
                calls = message.get("tool_calls") or []
                if not calls:
                    answer = str(message.get("content") or "")
                    break

                messages.append(message)
                for call in calls:
                    tool_calls += 1
                    fn = call.get("function") or {}
                    fn_name = str(fn.get("name", ""))
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except json.JSONDecodeError:
                        parsed_args = {}
                    result_text = toolkit.execute(fn_name, parsed_args)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.get("id", f"call_{tool_calls}"),
                            "content": result_text,
                        }
                    )
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, urllib.error.URLError) as exc:
            error = str(exc)

        wall_ms = max(0.0, (time.perf_counter() - t0) * 1000.0 - retry_sleep_ms)
        return RunnerResult(
            answer=answer,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            total_tokens=input_tokens + output_tokens,
            tool_calls=tool_calls,
            turns=turns,
            llm_wall_ms=round(wall_ms, 2),
            error=error,
            resolved_model=resolved_model or self.model,
        )


class AnthropicRunner(BaseRunner):
    """Anthropic Messages API runner with full read-only tool loop."""

    name = "anthropic"

    def __init__(self, model: str = "claude-sonnet-4-20250514", base_url: str = "", api_key: str = "") -> None:
        self.model = model or "claude-sonnet-4-20250514"
        self.base_url = (base_url or "https://api.anthropic.com").rstrip("/")
        self._api_key = api_key.strip()

    def run_task(
        self,
        prompt: str,
        toolkit: RepoToolkit,
        *,
        max_turns: int = 15,
        task: TaskSpec | None = None,
        has_map: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        del task, has_map
        api_key = self._api_key or os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY environment variable is not set")

        url = f"{self.base_url}/v1/messages"
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
        tools = [
            {
                "name": s["name"],
                "description": s["description"],
                "input_schema": s["parameters"],
            }
            for s in TOOL_SCHEMAS
        ]
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]

        t0 = time.perf_counter()
        input_tokens = output_tokens = cached_tokens = tool_calls = turns = 0
        retry_sleep_ms = 0.0
        answer = ""
        error = ""
        resolved_model = ""

        try:
            for turns in range(1, max_turns + 1):
                if cancel_event is not None and cancel_event.is_set():
                    error = "Cancelled"
                    break
                resp, slept_ms = _http_post_json(
                    url,
                    headers,
                    {
                        "model": self.model,
                        "max_tokens": 2048,
                        "system": SYSTEM_PROMPT,
                        "messages": messages,
                        "tools": tools,
                        "temperature": 0,
                    },
                    cancel_event=cancel_event,
                )
                retry_sleep_ms += slept_ms
                if not resolved_model and isinstance(resp.get("model"), str) and resp["model"].strip():
                    resolved_model = resp["model"].strip()
                usage = resp.get("usage") or {}
                # Anthropic input_tokens excludes cache_read_input_tokens and cache_creation_input_tokens.
                # Fold cache_creation_input_tokens into uncached input (exact 1.25x billing deferred).
                uncached_in = int(usage.get("input_tokens", 0)) + int(
                    usage.get("cache_creation_input_tokens", 0)
                )
                cached_in = int(usage.get("cache_read_input_tokens", 0))
                input_tokens += uncached_in + cached_in
                output_tokens += int(usage.get("output_tokens", 0))
                cached_tokens += cached_in

                content = resp.get("content") or []
                tool_uses = [block for block in content if block.get("type") == "tool_use"]
                if not tool_uses:
                    answer = "\n".join(
                        str(block.get("text", "")) for block in content if block.get("type") == "text"
                    ).strip()
                    break

                messages.append({"role": "assistant", "content": content})
                tool_results: list[dict[str, Any]] = []
                for block in tool_uses:
                    tool_calls += 1
                    res = toolkit.execute(str(block.get("name", "")), block.get("input") or {})
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.get("id", f"tool_{tool_calls}"),
                            "content": res,
                        }
                    )
                messages.append({"role": "user", "content": tool_results})
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, urllib.error.URLError) as exc:
            error = str(exc)

        wall_ms = max(0.0, (time.perf_counter() - t0) * 1000.0 - retry_sleep_ms)
        return RunnerResult(
            answer=answer,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            total_tokens=input_tokens + output_tokens,
            tool_calls=tool_calls,
            turns=turns,
            llm_wall_ms=round(wall_ms, 2),
            error=error,
            resolved_model=resolved_model or self.model,
        )


class GeminiRunner(BaseRunner):
    """Gemini generateContent REST runner with full read-only tool loop."""

    name = "gemini"

    def __init__(self, model: str = "gemini-3.1-flash-lite", base_url: str = "", api_key: str = "") -> None:
        self.model = model or "gemini-3.1-flash-lite"
        self.base_url = (base_url or "https://generativelanguage.googleapis.com").rstrip("/")
        self._api_key = api_key.strip()

    def run_task(
        self,
        prompt: str,
        toolkit: RepoToolkit,
        *,
        max_turns: int = 15,
        task: TaskSpec | None = None,
        has_map: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        del task, has_map
        api_key = self._api_key or os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY environment variable is not set")

        url = f"{self.base_url}/v1beta/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": api_key}
        declarations = [
            {
                "name": s["name"],
                "description": s["description"],
                "parameters": s["parameters"],
            }
            for s in TOOL_SCHEMAS
        ]
        contents: list[dict[str, Any]] = [{"role": "user", "parts": [{"text": prompt}]}]

        t0 = time.perf_counter()
        input_tokens = output_tokens = cached_tokens = tool_calls = turns = 0
        retry_sleep_ms = 0.0
        answer = ""
        error = ""
        resolved_model = ""

        try:
            for turns in range(1, max_turns + 1):
                if cancel_event is not None and cancel_event.is_set():
                    error = "Cancelled"
                    break
                resp, slept_ms = _http_post_json(
                    url,
                    headers,
                    {
                        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                        "contents": contents,
                        "tools": [{"functionDeclarations": declarations}],
                        "generationConfig": {"temperature": 0},
                    },
                    cancel_event=cancel_event,
                )
                retry_sleep_ms += slept_ms
                raw_ver = resp.get("modelVersion") or resp.get("model")
                if not resolved_model and isinstance(raw_ver, str) and raw_ver.strip():
                    resolved_model = raw_ver.strip()
                usage = resp.get("usageMetadata") or {}
                input_tokens += int(usage.get("promptTokenCount", 0))
                output_tokens += int(usage.get("candidatesTokenCount", 0)) + int(usage.get("thoughtsTokenCount", 0))
                cached_tokens += int(usage.get("cachedContentTokenCount", 0))

                candidate = (resp.get("candidates") or [{}])[0]
                content = candidate.get("content") or {"role": "model", "parts": []}
                parts = content.get("parts") or []
                fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                if not fn_calls:
                    answer = "\n".join(str(p.get("text", "")) for p in parts if "text" in p).strip()
                    break

                contents.append(content)
                response_parts: list[dict[str, Any]] = []
                for call in fn_calls:
                    tool_calls += 1
                    fname = str(call.get("name", ""))
                    res = toolkit.execute(fname, call.get("args") or {})
                    response_parts.append(
                        {
                            "functionResponse": {
                                "name": fname,
                                "response": {"result": res},
                            }
                        }
                    )
                contents.append({"role": "user", "parts": response_parts})
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, urllib.error.URLError) as exc:
            error = str(exc)

        wall_ms = max(0.0, (time.perf_counter() - t0) * 1000.0 - retry_sleep_ms)
        return RunnerResult(
            answer=answer,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            total_tokens=input_tokens + output_tokens,
            tool_calls=tool_calls,
            turns=turns,
            llm_wall_ms=round(wall_ms, 2),
            error=error,
            resolved_model=resolved_model or self.model,
        )


def _run_cli_command(
    cmd: list[str],
    cwd: str,
    *,
    stdin_text: str | None = None,
    timeout: int = 300,
) -> tuple[str, str, int, float]:
    executable = shutil.which(cmd[0])
    if not executable:
        raise FileNotFoundError(f"CLI executable '{cmd[0]}' not found on PATH")
    t0 = time.perf_counter()
    proc = subprocess.run(
        [executable, *cmd[1:]],
        cwd=cwd,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return proc.stdout, proc.stderr, proc.returncode, round(elapsed_ms, 2)


class ClaudeCliRunner(BaseRunner):
    """Wrapper for Claude Code CLI (`claude -p --output-format json`)."""

    name = "claude-cli"

    def __init__(self, model: str = "", effort: str = "") -> None:
        self.model = model
        self.effort = effort.strip()
        self._cli_version_cache: str | None = None

    @property
    def cli_version(self) -> str:
        if self._cli_version_cache is None:
            self._cli_version_cache = _probe_cli_version("claude")
        return self._cli_version_cache

    def get_runner_metadata(self) -> dict[str, str]:
        return {
            "model": self.model,
            "resolved_model": self.model,
            "effort": self.effort,
            "cli_version": self.cli_version,
        }

    def run_task(
        self,
        prompt: str,
        toolkit: RepoToolkit,
        *,
        max_turns: int = 15,
        task: TaskSpec | None = None,
        has_map: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        del max_turns, task, has_map
        if cancel_event is not None and cancel_event.is_set():
            return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error="Cancelled")
        cmd = ["claude", "-p", "--output-format", "json", "--allowedTools", "Read,Glob,Grep"]
        if self.model:
            cmd.extend(["--model", self.model])
        if self.effort:
            cmd.extend(["--effort", self.effort])
        try:
            stdout, stderr, code, elapsed_ms = _run_cli_command(cmd, str(toolkit.root), stdin_text=prompt)
        except (OSError, subprocess.SubprocessError) as exc:
            return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error=str(exc))
        if code != 0 and not stdout.strip():
            err_msg = (stderr.strip() or f"CLI exited with code {code}")[:500]
            return RunnerResult("", 0, 0, 0, 0, 0, 0, elapsed_ms, error=err_msg)
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            answer_raw = stdout.strip()
            if code != 0 and not answer_raw:
                return RunnerResult("", 0, 0, 0, 0, 0, 0, elapsed_ms, error=(stderr.strip() or f"CLI exited with code {code}")[:500])
            in_tok = _estimate_tokens(prompt)
            out_tok = _estimate_tokens(answer_raw)
            return RunnerResult(answer_raw, in_tok, out_tok, 0, in_tok + out_tok, 0, 1, elapsed_ms, resolved_model=self.model)

        usage = data.get("usage") or {}
        # Claude Code JSON input_tokens excludes cache_read_input_tokens and cache_creation_input_tokens.
        # Fold cache_creation_input_tokens into uncached input (exact 1.25x billing deferred).
        uncached_in = int(usage.get("input_tokens", 0)) + int(
            usage.get("cache_creation_input_tokens", 0)
        )
        cached = int(usage.get("cache_read_input_tokens", 0))
        in_tok = uncached_in + cached
        out_tok = int(usage.get("output_tokens", 0))
        raw_model = data.get("model")
        resolved_model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else self.model
        answer = str(data.get("result") or data.get("text") or "")
        if code != 0 and not answer.strip():
            err_msg = (stderr.strip() or str(data.get("error") or f"CLI exited with code {code}"))[:500]
            return RunnerResult("", 0, 0, 0, 0, 0, 0, elapsed_ms, error=err_msg)
        turns = int(data.get("num_turns", 1))
        return RunnerResult(
            answer=answer,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached,
            total_tokens=in_tok + out_tok,
            tool_calls=max(0, turns - 1),
            turns=turns,
            llm_wall_ms=elapsed_ms,
            resolved_model=resolved_model,
        )


class CodexCliRunner(BaseRunner):
    """Wrapper for OpenAI Codex CLI (`codex exec --json --sandbox read-only --skip-git-repo-check -`)."""

    name = "codex-cli"

    def __init__(self, model: str = "", effort: str = "") -> None:
        self.model = model
        self.effort = effort.strip()
        self._cli_version_cache: str | None = None
        self._config_defaults_cache: tuple[str, str] | None = None

    @property
    def cli_version(self) -> str:
        if self._cli_version_cache is None:
            self._cli_version_cache = _probe_cli_version("codex")
        return self._cli_version_cache

    def _get_config_defaults(self) -> tuple[str, str]:
        if self._config_defaults_cache is None:
            self._config_defaults_cache = _read_codex_config_defaults()
        return self._config_defaults_cache

    def get_runner_metadata(self) -> dict[str, str]:
        cfg_model, cfg_effort = self._get_config_defaults()
        return {
            "model": self.model,
            "resolved_model": self.model or cfg_model,
            "effort": self.effort or cfg_effort,
            "cli_version": self.cli_version,
        }

    def run_task(
        self,
        prompt: str,
        toolkit: RepoToolkit,
        *,
        max_turns: int = 15,
        task: TaskSpec | None = None,
        has_map: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        del max_turns, task, has_map
        if cancel_event is not None and cancel_event.is_set():
            return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error="Cancelled")
        cmd = ["codex", "exec", "--json", "--sandbox", "read-only", "--skip-git-repo-check"]
        if self.model:
            cmd.extend(["-m", self.model])
        if self.effort:
            cmd.extend(["-c", f'model_reasoning_effort="{self.effort}"'])
        cmd.append("-")
        try:
            stdout, stderr, code, elapsed_ms = _run_cli_command(cmd, str(toolkit.root), stdin_text=prompt)
        except (OSError, subprocess.SubprocessError) as exc:
            return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error=str(exc))
        if code != 0 and not stdout.strip():
            err_msg = (stderr.strip() or f"CLI exited with code {code}")[:500]
            return RunnerResult("", 0, 0, 0, 0, 0, 0, elapsed_ms, error=err_msg)

        in_tok = out_tok = cached = tool_calls = turns = 0
        answer_parts: list[str] = []
        event_errors: list[str] = []
        resolved_model = ""
        for line in stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not resolved_model and isinstance(evt.get("model"), str) and evt["model"].strip():
                resolved_model = evt["model"].strip()
            evt_type = str(evt.get("type", ""))
            if evt_type in {"error", "turn.failed"}:
                err_obj = evt.get("error") or evt.get("message") or ""
                if isinstance(err_obj, dict):
                    err_obj = err_obj.get("message") or json.dumps(err_obj)
                if err_obj:
                    event_errors.append(str(err_obj))
            item = evt.get("item") if isinstance(evt.get("item"), dict) else None
            item_type = str(item.get("type", "")) if item is not None else ""
            if evt_type in {"tool_call", "command_execution"} or (
                evt_type == "item.completed"
                and item_type in {"command_execution", "tool_call", "mcp_tool_call", "web_search"}
            ):
                tool_calls += 1
            if "usage" in evt and isinstance(evt["usage"], dict):
                u = evt["usage"]
                in_tok += int(u.get("input_tokens", 0))
                out_tok += int(u.get("output_tokens", 0))
                cached += int(u.get("cached_input_tokens", 0))
            if evt_type == "turn.completed":
                turns += 1
            if item and item_type == "agent_message" and item.get("text"):
                answer_parts.append(str(item["text"]))
        answer = "\n".join(answer_parts).strip()
        if code != 0 and not answer:
            err_msg = (event_errors[-1] if event_errors else stderr.strip() or f"CLI exited with code {code}")[:500]
            return RunnerResult("", 0, 0, 0, 0, 0, 0, elapsed_ms, error=err_msg)
        if not answer:
            answer = stdout.strip()
        if in_tok == 0 and out_tok == 0 and answer:
            in_tok = _estimate_tokens(prompt)
            out_tok = _estimate_tokens(answer)
        if not resolved_model:
            resolved_model = self.model or self._get_config_defaults()[0]
        return RunnerResult(
            answer=answer,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached,
            total_tokens=in_tok + out_tok,
            tool_calls=tool_calls,
            turns=max(1, turns),
            llm_wall_ms=elapsed_ms,
            resolved_model=resolved_model,
        )


class AgyCliRunner(BaseRunner):
    """Wrapper for Antigravity CLI (`agy --output-format stream-json --disable-slash-commands -p <prompt>`)."""

    name = "agy-cli"

    def __init__(self, model: str = "", effort: str = "") -> None:
        self.model = model
        self.effort = effort.strip()
        self._cli_version_cache: str | None = None

    @property
    def cli_version(self) -> str:
        if self._cli_version_cache is None:
            self._cli_version_cache = _probe_cli_version("agy")
        return self._cli_version_cache

    def get_runner_metadata(self) -> dict[str, str]:
        return {
            "model": self.model,
            "resolved_model": self.model,
            "effort": self.effort,
            "cli_version": self.cli_version,
        }

    def run_task(
        self,
        prompt: str,
        toolkit: RepoToolkit,
        *,
        max_turns: int = 15,
        task: TaskSpec | None = None,
        has_map: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        del max_turns
        if cancel_event is not None and cancel_event.is_set():
            return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error="Cancelled")
        readonly_prefix = (
            "Answer directly using ONLY built-in read-only file inspection tools "
            "(read_file, view_file, list_dir, grep_search, find_by_name). "
            "Do NOT call run_command or any shell/terminal commands (they are blocked), "
            "do NOT edit files, and do NOT draft a plan.\n\n"
        )
        prompt_arg = readonly_prefix + prompt
        if (
            sys.platform == "win32"
            and len(prompt_arg) > 28_000
            and has_map
            and (toolkit.root / "AI_CODEBASE_MAP.md").is_file()
            and task is not None
        ):
            prompt_arg = (
                readonly_prefix
                + "Read AI_CODEBASE_MAP.md in the workspace root as a deterministic routing index (not a substitute for missing files).\n"
                "Answer directly from AI_CODEBASE_MAP.md when it already covers the requested file paths, symbols, "
                "commands, routes, or dependency edges; check the live repo with read_file or grep_search if anything "
                "needed is absent, looks stale, or requires line-level detail.\n\n"
                f"Task:\n{task.prompt}"
            )
        cmd = [
            "agy",
            "--output-format",
            "stream-json",
            "--disable-slash-commands",
            "--add-dir",
            str(toolkit.root),
        ]
        if self.model:
            cmd.extend(["--model", self.model])
        if self.effort:
            cmd.extend(["--effort", self.effort])
        cmd.extend(["-p", prompt_arg])
        try:
            stdout, stderr, code, elapsed_ms = _run_cli_command(cmd, str(toolkit.root))
        except (OSError, subprocess.SubprocessError) as exc:
            return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error=str(exc))
        if code != 0 and not stdout.strip():
            err_msg = (stderr.strip() or f"CLI exited with code {code}")[:500]
            return RunnerResult("", 0, 0, 0, 0, 0, 0, elapsed_ms, error=err_msg)

        tool_calls = 0
        llm_turns = 0
        result_obj: dict[str, Any] | None = None
        for raw_line in stdout.splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(evt, dict):
                continue
            evt_type = evt.get("event")
            if evt_type == "step_update":
                su = evt.get("step_update") or {}
                if isinstance(su, dict) and su.get("state") == "DONE":
                    step_type = su.get("step_type")
                    if step_type == "tool":
                        tool_calls += 1
                    elif step_type == "agent_response":
                        llm_turns += 1
            elif evt_type == "result" and isinstance(evt.get("result"), dict):
                result_obj = evt["result"]

        if result_obj is None:
            try:
                parsed = json.loads(stdout)
                if isinstance(parsed, dict):
                    result_obj = parsed
            except json.JSONDecodeError:
                answer_raw = stdout.strip()
                if code != 0 and not answer_raw:
                    err_msg = (stderr.strip() or f"CLI exited with code {code}")[:500]
                    return RunnerResult("", 0, 0, 0, 0, 0, 0, elapsed_ms, error=err_msg)
                in_tok = _estimate_tokens(prompt_arg)
                out_tok = _estimate_tokens(answer_raw)
                return RunnerResult(answer_raw, in_tok, out_tok, 0, in_tok + out_tok, tool_calls, max(1, llm_turns), elapsed_ms, resolved_model=self.model)

        status = str(result_obj.get("status") or "").upper()
        answer = str(result_obj.get("response") or result_obj.get("text") or "")
        if status == "ERROR" or (code != 0 and not answer.strip()):
            err_msg = (str(result_obj.get("error") or "") or stderr.strip() or f"CLI exited with code {code}")[:500]
            return RunnerResult("", 0, 0, 0, 0, 0, 0, elapsed_ms, error=err_msg)

        raw_model = result_obj.get("model")
        resolved_model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else self.model
        usage = result_obj.get("usage") or {}
        uncached_in = int(usage.get("input_tokens", 0))
        cached = int(usage.get("cache_read_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        in_tok = uncached_in + cached
        total_tok = in_tok + out_tok
        if in_tok == 0 and out_tok == 0 and answer:
            in_tok = _estimate_tokens(prompt_arg)
            out_tok = _estimate_tokens(answer)
            total_tok = in_tok + out_tok
        turns = max(1, llm_turns or int(result_obj.get("num_turns", 1)))
        denied_err = ""
        denied = result_obj.get("denied_actions")
        if isinstance(denied, list) and denied:
            names = [
                str(d.get("display_name") or d.get("action") or "tool")
                if isinstance(d, dict)
                else str(d)
                for d in denied
            ]
            if not answer.strip() or turns <= 1:
                denied_err = f"CLI blocked by denied_actions ({', '.join(names[:3])}); trial incomplete"
        return RunnerResult(
            answer=answer,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached,
            total_tokens=total_tok,
            tool_calls=tool_calls,
            turns=turns,
            llm_wall_ms=elapsed_ms,
            error=denied_err,
            resolved_model=resolved_model,
        )


class MockRunner(BaseRunner):
    """Deterministic offline runner for verifying the benchmark harness without API calls."""

    name = "mock"

    def __init__(self, model: str = "mock-v1", negative_tasks: set[str] | None = None) -> None:
        self.model = model
        self.negative_tasks = set(negative_tasks or ())

    def run_task(
        self,
        prompt: str,
        toolkit: RepoToolkit,
        *,
        max_turns: int = 15,
        task: TaskSpec | None = None,
        has_map: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        del max_turns
        if cancel_event is not None and cancel_event.is_set():
            return RunnerResult("", 0, 0, 0, 0, 0, 0, 0.0, error="Cancelled")
        is_negative = bool(task and task.id in self.negative_tasks)
        base_prompt_tokens = _estimate_tokens(prompt)

        if not has_map:
            tool_outputs: list[str] = []
            tool_outputs.append(toolkit.execute("list_dir", {"path": "."}))
            if task and task.expected_files:
                for rel in task.expected_files[:2]:
                    tool_outputs.append(toolkit.execute("read_file", {"path": rel, "start_line": 1, "end_line": 80}))
            else:
                tool_outputs.append(toolkit.execute("glob_files", {"pattern": "**/*.py", "limit": 20}))
            tool_calls = len(tool_outputs) + 2
            input_tokens = base_prompt_tokens + sum(_estimate_tokens(t) for t in tool_outputs) + 1200
            output_tokens = 280
            llm_wall_ms = 900.0 + tool_calls * 180.0
            turns = tool_calls
        elif is_negative:
            tool_calls = 6
            input_tokens = base_prompt_tokens + 4200
            output_tokens = 450
            llm_wall_ms = 2400.0
            turns = 6
        else:
            tool_calls = 1
            input_tokens = base_prompt_tokens + 120
            output_tokens = 180
            llm_wall_ms = 420.0
            turns = 2

        if task:
            parts = [
                f"Files: {', '.join(task.expected_files)}",
                f"Symbols: {', '.join(task.expected_symbols)}",
                f"Details: {', '.join(task.expected_keywords)}",
            ]
            answer = "[MOCK OFFLINE ANSWER - NOT A REAL LLM MEASUREMENT]\n" + "\n".join(parts)
        else:
            answer = "[MOCK OFFLINE ANSWER]"

        return RunnerResult(
            answer=answer,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=0,
            total_tokens=input_tokens + output_tokens,
            tool_calls=tool_calls,
            turns=turns,
            llm_wall_ms=round(llm_wall_ms, 2),
        )


def _http_get_json(
    url: str,
    headers: dict[str, str],
    timeout: int = 20,
) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Connection failed: {exc}") from exc


_OPENAI_NON_CHAT_TOKENS = (
    "whisper",
    "tts",
    "dall-e",
    "embedding",
    "moderation",
    "babbage",
    "davinci",
    "sora",
    "transcribe",
    "realtime",
)

_CLI_BINARIES = {
    "agy-cli": "agy",
    "claude-cli": "claude",
    "codex-cli": "codex",
}


def _gemini_model_sort_key(item: dict[str, str]) -> tuple[int, str]:
    mid = item["id"].lower()
    if mid == "gemini-3.1-flash-lite":
        return (0, mid)
    if mid.startswith("gemini-3."):
        return (1, mid)
    if mid.startswith("gemini-2.5-"):
        return (2, mid)
    return (3, mid)


def _openai_model_sort_key(item: dict[str, str]) -> tuple[int, str]:
    mid = item["id"].lower()
    if mid == "gpt-4o-mini":
        return (0, mid)
    if mid == "gpt-4o":
        return (1, mid)
    if mid.startswith("gpt-5"):
        return (2, mid)
    return (3, mid)


def list_provider_models(
    provider: str,
    *,
    api_key: str = "",
    base_url: str = "",
    timeout: int = 20,
) -> list[dict[str, str]]:
    """Verify provider credentials/connectivity and return compatible selectable models."""
    key = provider.strip().lower()
    token = api_key.strip()

    if key == "mock":
        return [{"id": "mock-v1", "label": "mock-v1 (offline demo)"}]

    if key in _CLI_BINARIES:
        bin_name = _CLI_BINARIES[key]
        exe = shutil.which(bin_name)
        if not exe:
            raise RuntimeError(f"CLI '{bin_name}' not found on PATH.")
        default_entry = [{"id": "", "label": f"{bin_name} default"}]
        if key == "agy-cli":
            try:
                proc = subprocess.run(
                    [exe, "models"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    check=False,
                )
                if proc.returncode == 0:
                    parsed: list[dict[str, str]] = []
                    seen_ids: set[str] = set()
                    for raw_line in proc.stdout.splitlines():
                        line = raw_line.strip()
                        if not line or "\t" not in line:
                            continue
                        mid, label = line.split("\t", 1)
                        mid = mid.strip()
                        label = label.strip()
                        if mid and mid not in seen_ids:
                            seen_ids.add(mid)
                            parsed.append({"id": mid, "label": f"{label} ({mid})" if label else mid})
                    if parsed:
                        return [*default_entry, *parsed]
            except (OSError, subprocess.SubprocessError):
                pass
        return default_entry

    if key == "gemini":
        if not token:
            raise ValueError("API key is required.")
        root = (base_url or "https://generativelanguage.googleapis.com").rstrip("/")
        data = _http_get_json(
            f"{root}/v1beta/models?pageSize=200",
            {"x-goog-api-key": token},
            timeout=timeout,
        )
        models: list[dict[str, str]] = []
        seen: set[str] = set()
        for entry in data.get("models") or []:
            if not isinstance(entry, dict):
                continue
            methods = entry.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            raw_name = str(entry.get("name") or "")
            mid = raw_name.removeprefix("models/").strip()
            low = mid.lower()
            if not mid or mid in seen or "embedding" in low or "aqa" in low:
                continue
            seen.add(mid)
            display = str(entry.get("displayName") or "").strip()
            label = f"{mid} ({display})" if display and display.lower() != mid.lower() else mid
            models.append({"id": mid, "label": label})
        models.sort(key=_gemini_model_sort_key)
        if not models:
            raise RuntimeError("Provider returned no compatible models.")
        return models

    if key == "openai":
        if not token:
            raise ValueError("API key is required.")
        root = (base_url or "https://api.openai.com/v1").rstrip("/")
        data = _http_get_json(
            f"{root}/models",
            {"Authorization": f"Bearer {token}"},
            timeout=timeout,
        )
        is_official = "api.openai.com" in root.lower()
        models = []
        seen = set()
        for entry in data.get("data") or []:
            if not isinstance(entry, dict):
                continue
            mid = str(entry.get("id") or "").strip()
            low = mid.lower()
            if not mid or mid in seen:
                continue
            if is_official and any(tok in low for tok in _OPENAI_NON_CHAT_TOKENS):
                continue
            seen.add(mid)
            models.append({"id": mid, "label": mid})
        models.sort(key=_openai_model_sort_key)
        if not models:
            raise RuntimeError("Provider returned no compatible models.")
        return models

    if key == "anthropic":
        if not token:
            raise ValueError("API key is required.")
        root = (base_url or "https://api.anthropic.com").rstrip("/")
        data = _http_get_json(
            f"{root}/v1/models",
            {"x-api-key": token, "anthropic-version": "2023-06-01"},
            timeout=timeout,
        )
        models = []
        seen = set()
        for entry in data.get("data") or []:
            if not isinstance(entry, dict):
                continue
            mid = str(entry.get("id") or "").strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            display = str(entry.get("display_name") or "").strip()
            label = f"{mid} ({display})" if display and display.lower() != mid.lower() else mid
            models.append({"id": mid, "label": label})
        models.sort(key=lambda item: item["id"].lower())
        if not models:
            raise RuntimeError("Provider returned no compatible models.")
        return models

    raise ValueError(
        f"Unknown provider '{provider}'. Valid options: "
        "gemini, openai, anthropic, agy-cli, claude-cli, codex-cli, mock"
    )


def build_runner(
    name: str,
    *,
    model: str = "",
    base_url: str = "",
    api_key: str = "",
    effort: str = "",
) -> BaseRunner:
    """Instantiate a benchmark runner by CLI/UI name."""
    key = name.strip().lower()
    if key == "openai":
        return OpenAIRunner(model=model, base_url=base_url, api_key=api_key)
    if key == "anthropic":
        return AnthropicRunner(model=model, base_url=base_url, api_key=api_key)
    if key == "gemini":
        return GeminiRunner(model=model, base_url=base_url, api_key=api_key)
    if key == "agy-cli":
        return AgyCliRunner(model=model, effort=effort)
    if key == "claude-cli":
        return ClaudeCliRunner(model=model, effort=effort)
    if key == "codex-cli":
        return CodexCliRunner(model=model, effort=effort)
    if key == "mock":
        return MockRunner(model=model or "mock-v1")
    raise ValueError(
        f"Unknown runner '{name}'. Valid options: "
        "openai, anthropic, gemini, agy-cli, claude-cli, codex-cli, mock"
    )
