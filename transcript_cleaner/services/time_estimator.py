from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from transcript_cleaner.config import app_dir, ensure_app_dir


TIMING_HISTORY_FILENAME = "timing_history.json"
MAX_SAMPLES = 20


@dataclass(frozen=True)
class TimingSample:
    total_tokens: int
    duration_seconds: float


@dataclass(frozen=True)
class TimeEstimate:
    low_seconds: int
    high_seconds: int
    expected_seconds: int
    estimated_total_tokens: int
    source: str  # "history" | "heuristic"


def _history_path() -> Path:
    return app_dir() / TIMING_HISTORY_FILENAME


def load_timing_samples(path: Path | None = None) -> list[TimingSample]:
    ensure_app_dir()
    p = path or _history_path()
    if not p.exists():
        return []

    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []

    if not isinstance(data, list):
        return []

    samples: list[TimingSample] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        total_tokens = item.get("total_tokens")
        duration_seconds = item.get("duration_seconds")
        if isinstance(total_tokens, int) and total_tokens > 0 and isinstance(duration_seconds, (int, float)) and duration_seconds > 0:
            samples.append(TimingSample(total_tokens=total_tokens, duration_seconds=float(duration_seconds)))
    return samples[-MAX_SAMPLES:]


def save_timing_samples(samples: list[TimingSample], path: Path | None = None) -> None:
    ensure_app_dir()
    p = path or _history_path()
    trimmed = samples[-MAX_SAMPLES:]
    payload = [
        {
            "total_tokens": s.total_tokens,
            "duration_seconds": round(s.duration_seconds, 3),
        }
        for s in trimmed
    ]
    p.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def append_timing_sample(sample: TimingSample, path: Path | None = None) -> None:
    samples = load_timing_samples(path=path)
    samples.append(sample)
    save_timing_samples(samples, path=path)


def estimate_duration(input_char_count: int, prompt_char_count: int = 0, samples: list[TimingSample] | None = None) -> TimeEstimate:
    # Approximate English tokenization.
    input_tokens = max(1, int((input_char_count + prompt_char_count) / 4))
    # Cleaning usually yields output somewhat smaller than input.
    estimated_total_tokens = max(1, int(input_tokens * 1.7))

    data = samples or []
    if len(data) >= 3:
        speeds = [s.total_tokens / s.duration_seconds for s in data if s.duration_seconds > 0]
        if speeds:
            tokens_per_second = median(speeds)
            expected = max(5, int(estimated_total_tokens / max(tokens_per_second, 1.0)))
            low = max(5, int(expected * 0.7))
            high = max(low + 3, int(expected * 1.5))
            return TimeEstimate(
                low_seconds=low,
                high_seconds=high,
                expected_seconds=expected,
                estimated_total_tokens=estimated_total_tokens,
                source="history",
            )

    # Heuristic fallback for first runs.
    if estimated_total_tokens <= 2500:
        low, high = 10, 30
    elif estimated_total_tokens <= 8000:
        low, high = 25, 75
    elif estimated_total_tokens <= 20000:
        low, high = 60, 180
    else:
        low, high = 180, 600
    expected = int((low + high) / 2)
    return TimeEstimate(
        low_seconds=low,
        high_seconds=high,
        expected_seconds=expected,
        estimated_total_tokens=estimated_total_tokens,
        source="heuristic",
    )

