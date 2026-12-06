"""
Bekleyen (PDF kapanınca yazılacak) yorumların diske kalıcı kaydı.

Uygulama kapatılsa bile bekleyen işlemler %APPDATA%\\PdfTopluYorum\\pending.json içinde
saklanır; uygulama bir sonraki açılışta PDF kapalıysa yorumları otomatik uygular.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

from pdf_engine import apply_batch_comments_to_pdf, apply_comments_to_pdf, replace_comments_batch

RESULT_APPLIED = "applied"
RESULT_LOCKED = "locked"
RESULT_GONE = "gone"
RESULT_ERROR = "error"


def store_path() -> Path:
    override = os.environ.get("PDF_TOPLU_YORUM_STORE")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "PdfTopluYorum" / "pending.json"


def load_pending() -> Dict[str, dict]:
    path = store_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("ops")}
    except (OSError, ValueError):
        pass
    return {}


def save_pending(pending: Dict[str, dict]) -> None:
    path = store_path()
    try:
        if not pending:
            if path.exists():
                path.unlink()
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(pending, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def file_signature(path: str) -> Optional[List[float]]:
    try:
        st = os.stat(path)
        return [st.st_mtime, float(st.st_size)]
    except OSError:
        return None


def _remove_quiet(path: Optional[str]) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _rebuild_from_ops(target: str, ops: List[dict]) -> str:
    """PDF bekleme sırasında değiştiyse: kayıtlı işlemleri güncel dosya üzerine yeniden uygular."""
    try:
        for op in ops:
            if op.get("kind") == "batch_add":
                apply_batch_comments_to_pdf(
                    input_pdf=target,
                    output_pdf=target,
                    entries=op.get("entries", []),
                    default_style=op.get("style", "highlight"),
                    default_color_rgb=tuple(op["color"]),
                    author=op.get("author", ""),
                    case_sensitive=bool(op.get("case_sensitive", False)),
                    whole_word=bool(op.get("whole_word", True)),
                    prefix_match=bool(op.get("prefix_match", True)),
                    include_word_family=bool(op.get("include_word_family", False)),
                    word_family_lang=op.get("word_family_lang", "en"),
                    pos_tag_lang=op.get("pos_tag_lang", "tr"),
                    page_range=op.get("page_range", ""),
                    use_entry_styles=bool(op.get("use_entry_styles", True)),
                    skip_duplicates=True,
                    defer_if_locked=False,
                )
                continue
            if op.get("kind") == "replace":
                items = op.get("items") or [
                    {
                        "old": op["old"],
                        "new": op["new"],
                        "partial": bool(op.get("partial", False)),
                    }
                ]
                replace_comments_batch(
                    input_pdf=target,
                    output_pdf=target,
                    items=items,
                    case_sensitive=bool(op.get("case_sensitive", False)),
                    defer_if_locked=False,
                )
                continue
            apply_comments_to_pdf(
                input_pdf=target,
                output_pdf=target,
                search_term=op["word"],
                comment_text=op["comment"],
                annot_style=op["style"],
                color_rgb=tuple(op["color"]),
                author=op.get("author", ""),
                case_sensitive=bool(op.get("case_sensitive", False)),
                whole_word=bool(op.get("whole_word", True)),
                prefix_match=bool(op.get("prefix_match", False)),
                include_word_family=bool(op.get("include_word_family", False)),
                word_family_lang=op.get("word_family_lang", "en"),
                pos_tag_lang=op.get("pos_tag_lang", "tr"),
                page_range=op.get("page_range", ""),
                skip_duplicates=True,  # yeniden denemeye karşı güvenli (çift yorum eklemez)
                defer_if_locked=False,
            )
    except PermissionError:
        return RESULT_LOCKED
    except Exception:
        return RESULT_ERROR
    return RESULT_APPLIED


def finalize_entry(target: str, entry: dict) -> str:
    """
    Tek bir bekleyen kaydı uygulamayı dener.
    - PDF değişmediyse hazır geçici dosyayı hedefin üzerine koyar (hızlı).
    - PDF bekleme sırasında değiştiyse işlemleri güncel dosyaya yeniden uygular (veri kaybı yok).
    """
    if not os.path.isfile(target):
        _remove_quiet(entry.get("tmp"))
        return RESULT_GONE

    tmp = entry.get("tmp")
    unchanged = file_signature(target) == entry.get("sig")

    if unchanged and tmp and os.path.isfile(tmp):
        try:
            os.replace(tmp, target)
            return RESULT_APPLIED
        except PermissionError:
            return RESULT_LOCKED
        except OSError:
            return RESULT_ERROR

    # PDF hâlâ açıksa (kilitliyse) boş yere yeniden açıp taramadan hemen dön
    try:
        with open(target, "r+b"):
            pass
    except PermissionError:
        return RESULT_LOCKED
    except OSError:
        return RESULT_ERROR

    result = _rebuild_from_ops(target, entry.get("ops", []))
    if result == RESULT_APPLIED:
        _remove_quiet(tmp)
    return result
