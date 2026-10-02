from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys


DEFAULT_MODEL = "claude-sonnet-4-6"
_selected_model = DEFAULT_MODEL

# USD per 1M tokens (estimate; may change). Update as desired.
MODEL_PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "claude-sonnet-4-7": {"input": 3.0, "output": 15.0},
    "claude-sonnet-latest": {"input": 3.0, "output": 15.0},
    "claude-sonnet-4-6": {"input": 3.0, "output": 15.0},
    "claude-sonnet-4-5": {"input": 3.0, "output": 15.0},
    "claude-sonnet-4-0": {"input": 3.0, "output": 15.0},
    "claude-3-5-haiku-latest": {"input": 0.25, "output": 1.25},
}


@dataclass(frozen=True)
class UsageReport:
    model: str
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    estimated_cost_usd: float | None
    stop_reason: str | None


class ClaudeClient:
    def __init__(self, api_key: str, model: str | None = None) -> None:
        self.api_key = api_key
        self.model = (model or get_selected_model()).strip() or DEFAULT_MODEL

        try:
            from anthropic import Anthropic  # type: ignore
        except Exception as e:
            _try_add_local_venv_site_packages()
            try:
                from anthropic import Anthropic  # type: ignore
            except Exception:
                raise RuntimeError(
                    "anthropic library is required (pip install anthropic). "
                    "If installed in this project, launch with .venv/bin/python."
                ) from e

        self._client = Anthropic(api_key=api_key)

    def close(self) -> None:
        """Best-effort close to abort in-flight HTTP work when supported."""
        try:
            close_fn = getattr(self._client, "close", None)
            if callable(close_fn):
                close_fn()
        except Exception:
            pass

    def clean_round1(self, *, system: str, user: str, max_tokens: int = 16000) -> tuple[str, UsageReport]:
        try:
            msg = self._client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except Exception as e:
            raise RuntimeError(_friendly_anthropic_error(e, self.model)) from e

        text = ""
        try:
            # anthropic returns content blocks; pull all text blocks
            for block in msg.content:
                if getattr(block, "type", None) == "text":
                    text += getattr(block, "text", "") or ""
        except Exception:
            # best effort fallback
            text = getattr(msg, "output_text", "") or ""

        usage = getattr(msg, "usage", None)
        in_tok = getattr(usage, "input_tokens", None) if usage is not None else None
        out_tok = getattr(usage, "output_tokens", None) if usage is not None else None
        total = None
        if isinstance(in_tok, int) and isinstance(out_tok, int):
            total = in_tok + out_tok

        response_model = getattr(msg, "model", None)
        model_used = response_model if isinstance(response_model, str) and response_model.strip() else self.model
        est = estimate_cost_usd(model_used, in_tok, out_tok)
        stop_reason = getattr(msg, "stop_reason", None)

        report = UsageReport(
            model=model_used,
            input_tokens=in_tok if isinstance(in_tok, int) else None,
            output_tokens=out_tok if isinstance(out_tok, int) else None,
            total_tokens=total,
            estimated_cost_usd=est,
            stop_reason=stop_reason if isinstance(stop_reason, str) else None,
        )
        return (text.strip(), report)


def estimate_cost_usd(model: str, input_tokens: int | None, output_tokens: int | None) -> float | None:
    pricing = MODEL_PRICING_USD_PER_1M.get(model)
    if not pricing:
        return None
    if not isinstance(input_tokens, int) or not isinstance(output_tokens, int):
        return None
    return (input_tokens / 1_000_000.0) * pricing["input"] + (output_tokens / 1_000_000.0) * pricing["output"]


def _friendly_anthropic_error(err: Exception, model: str) -> str:
    msg = str(err)
    lower = msg.lower()

    if "not_found_error" in lower or "model_not_found" in lower:
        return (
            f"The model '{model}' is not available for this API key/account. "
            "Please use a model your account supports (for example: claude-sonnet-4-6)."
        )
    if "authentication_error" in lower or "invalid x-api-key" in lower:
        return "Anthropic authentication failed. Please verify your API key in config and try again."
    if "rate_limit" in lower or "429" in lower:
        return "Anthropic rate limit reached. Please wait a moment and try again."
    return f"Anthropic API request failed: {msg}"


def _try_add_local_venv_site_packages() -> None:
    project_root = Path(__file__).resolve().parents[2]
    venv_dir = project_root / ".venv"
    if not venv_dir.is_dir():
        return

    candidates = (
        list((venv_dir / "lib").glob("python*/site-packages"))
        + [venv_dir / "Lib" / "site-packages"]  # Windows layout
    )
    for site_packages in candidates:
        if site_packages.is_dir():
            site_packages_str = str(site_packages)
            if site_packages_str not in sys.path:
                sys.path.insert(0, site_packages_str)
            return


def get_selected_model() -> str:
    return _selected_model


def select_startup_model(api_key: str | None) -> str:
    global _selected_model
    resolved = DEFAULT_MODEL
    key = (api_key or "").strip()
    if not key:
        _selected_model = resolved
        return _selected_model

    try:
        from anthropic import Anthropic  # type: ignore
    except Exception:
        _try_add_local_venv_site_packages()
        try:
            from anthropic import Anthropic  # type: ignore
        except Exception:
            _selected_model = resolved
            return _selected_model

    try:
        client = Anthropic(api_key=key)
        models_response = client.models.list()
        model_ids = _extract_model_ids(models_response)
        sonnet_ids = [
            mid
            for mid in model_ids
            if "sonnet" in mid.lower() and "opus" not in mid.lower() and "haiku" not in mid.lower()
        ]
        if sonnet_ids:
            resolved = sorted(sonnet_ids, reverse=True)[0]
        close_fn = getattr(client, "close", None)
        if callable(close_fn):
            close_fn()
    except Exception:
        resolved = DEFAULT_MODEL

    _selected_model = resolved
    return _selected_model


def _extract_model_ids(models_response: object) -> list[str]:
    data = getattr(models_response, "data", None)
    items: list[object]
    if isinstance(data, list):
        items = data
    else:
        try:
            items = list(models_response)  # type: ignore[arg-type]
        except Exception:
            items = []
    out: list[str] = []
    for item in items:
        model_id = getattr(item, "id", None)
        if isinstance(model_id, str) and model_id.strip():
            out.append(model_id.strip())
    return out

