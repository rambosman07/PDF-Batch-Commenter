"""
Kullanıcı tercihlerinin (renk, yorum tipi, yazar, seçenekler...) kalıcı kaydı.
Dosya: %APPDATA%\\PdfTopluYorum\\settings.json
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict


def settings_path() -> Path:
    override = os.environ.get("PDF_TOPLU_YORUM_SETTINGS")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "PdfTopluYorum" / "settings.json"


def load_settings() -> Dict[str, Any]:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: Dict[str, Any]) -> None:
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass
