from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


APP_DIR_NAME = ".transcript_cleaner"
CONFIG_FILENAME = "config.json"
CUSTOM_TERMS_FILENAME = "custom_terms.json"
CLEANING_LEVELS = ("Polished", "Orthographic", "Minimal")
DEFAULT_CLEANING_LEVEL = "Polished"
TRANSCRIPTION_SOURCES = ("Zoom", "Other")
DEFAULT_TRANSCRIPTION_SOURCE = "Zoom"


def app_dir() -> Path:
    return Path.home() / APP_DIR_NAME


def config_path() -> Path:
    return app_dir() / CONFIG_FILENAME


def custom_terms_path() -> Path:
    return app_dir() / CUSTOM_TERMS_FILENAME


def ensure_app_dir() -> None:
    app_dir().mkdir(parents=True, exist_ok=True)


def _best_effort_chmod_600(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except Exception:
        # Best effort; Windows / some FS may not support this.
        pass


@dataclass(frozen=True)
class AppConfig:
    anthropic_api_key: str | None = None
    dictionaries_folder: str | None = None
    current_dictionary: str | None = None
    cleaning_level: str = DEFAULT_CLEANING_LEVEL
    transcription_source: str = DEFAULT_TRANSCRIPTION_SOURCE
    other_interviewer_name: str = ""
    other_participant_name: str = ""
    other_interview_context: str = ""


def load_config() -> AppConfig:
    ensure_app_dir()
    p = config_path()
    if not p.exists():
        return AppConfig()

    try:
        data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return AppConfig()

    key = data.get("anthropic_api_key")
    api_key = key.strip() if isinstance(key, str) and key.strip() else None

    df = data.get("dictionaries_folder")
    dictionaries_folder = df.strip() if isinstance(df, str) and df.strip() else None

    cd = data.get("current_dictionary")
    current_dictionary = cd.strip() if isinstance(cd, str) and cd.strip() else None
    cl = data.get("cleaning_level")
    cleaning_level = cl.strip() if isinstance(cl, str) and cl.strip() else DEFAULT_CLEANING_LEVEL
    if cleaning_level not in CLEANING_LEVELS:
        cleaning_level = DEFAULT_CLEANING_LEVEL
    source = data.get("transcription_source")
    transcription_source = (
        source.strip() if isinstance(source, str) and source.strip() else DEFAULT_TRANSCRIPTION_SOURCE
    )
    if transcription_source not in TRANSCRIPTION_SOURCES:
        transcription_source = DEFAULT_TRANSCRIPTION_SOURCE
    interviewer = data.get("other_interviewer_name")
    other_interviewer_name = interviewer.strip() if isinstance(interviewer, str) else ""
    participant = data.get("other_participant_name")
    other_participant_name = participant.strip() if isinstance(participant, str) else ""
    context = data.get("other_interview_context")
    other_interview_context = context.strip() if isinstance(context, str) else ""

    return AppConfig(
        anthropic_api_key=api_key,
        dictionaries_folder=dictionaries_folder,
        current_dictionary=current_dictionary,
        cleaning_level=cleaning_level,
        transcription_source=transcription_source,
        other_interviewer_name=other_interviewer_name,
        other_participant_name=other_participant_name,
        other_interview_context=other_interview_context,
    )


def save_config(cfg: AppConfig) -> None:
    ensure_app_dir()
    p = config_path()
    payload = {
        "anthropic_api_key": cfg.anthropic_api_key or "",
        "dictionaries_folder": cfg.dictionaries_folder or "",
        "current_dictionary": cfg.current_dictionary or "",
        "cleaning_level": cfg.cleaning_level if cfg.cleaning_level in CLEANING_LEVELS else DEFAULT_CLEANING_LEVEL,
        "transcription_source": (
            cfg.transcription_source
            if cfg.transcription_source in TRANSCRIPTION_SOURCES
            else DEFAULT_TRANSCRIPTION_SOURCE
        ),
        "other_interviewer_name": (cfg.other_interviewer_name or "").strip(),
        "other_participant_name": (cfg.other_participant_name or "").strip(),
        "other_interview_context": (cfg.other_interview_context or "").strip(),
    }
    p.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    _best_effort_chmod_600(p)
