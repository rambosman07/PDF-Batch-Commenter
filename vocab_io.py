"""
Kelime/Yorum listesi dışa aktarma (Excel CSV / Anki TXT) ve toplu içe aktarma yardımcıları.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Dict, List, Optional, Tuple

from i18n import ANNOT_SHORT_LABELS, COLOR_LABELS, STYLE_LABELS

# Dışa/içe aktarmada tanınan renk ve tip eşlemeleri (TR + EN)
_COLOR_ALIAS_TO_KEY: Dict[str, str] = {}
for _lang_map in COLOR_LABELS.values():
    for _k, _lbl in _lang_map.items():
        if _k != "Diğer":
            _COLOR_ALIAS_TO_KEY[_lbl.lower()] = _k
            _COLOR_ALIAS_TO_KEY[_k.lower()] = _k

_STYLE_ALIAS_TO_CODE: Dict[str, str] = {
    "highlight": "highlight",
    "underline": "underline",
    "text": "text",
    "sticky note": "text",
}
for _src in (STYLE_LABELS, ANNOT_SHORT_LABELS):
    for _lang_map in _src.values():
        for _code, _lbl in _lang_map.items():
            if _code in ("highlight", "underline", "text"):
                _STYLE_ALIAS_TO_CODE[_lbl.lower()] = _code

_HEADER_WORDS = {"kelime", "word", "term", "terim", "aranan kelime"}
_HEADER_COMMENTS = {"yorum", "comment", "anlam", "meaning", "mevcut yorum", "current comment"}
_TEXT_SEP_RE = re.compile(r"\s*(?:\t|->|=>|=)\s*")


def normalize_color_key(raw: str) -> Optional[str]:
    return _COLOR_ALIAS_TO_KEY.get((raw or "").strip().lower())


def normalize_style_code(raw: str) -> Optional[str]:
    return _STYLE_ALIAS_TO_CODE.get((raw or "").strip().lower())


def export_vocab_csv(path: str, rows: List[dict], ui_lang: str = "tr") -> int:
    """
    Tablodaki kelimeleri Excel'de doğrudan açılan UTF-8 BOM + noktalı virgül (;) CSV olarak kaydeder.
    Her row: {"word", "comment", "style", "color_name", "count", "pages_txt"}
    """
    is_tr = ui_lang == "tr"
    headers = (
        ["Kelime", "Yorum", "Tip", "Renk", "Adet", "Sayfalar"]
        if is_tr
        else ["Word", "Comment", "Type", "Color", "Count", "Pages"]
    )
    short_styles = ANNOT_SHORT_LABELS.get(ui_lang, ANNOT_SHORT_LABELS["en"])
    color_map = COLOR_LABELS.get(ui_lang, COLOR_LABELS["en"])

    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(headers)
        for r in rows:
            style_lbl = short_styles.get(r.get("style", "highlight"), r.get("style", ""))
            color_lbl = color_map.get(r.get("color_name", ""), r.get("color_name", ""))
            writer.writerow(
                [
                    (r.get("word") or "").strip(),
                    (r.get("comment") or "").replace("\n", " ").strip(),
                    style_lbl,
                    color_lbl,
                    r.get("count", 0),
                    r.get("pages_txt", ""),
                ]
            )
    return len(rows)


def export_vocab_anki(path: str, rows: List[dict]) -> int:
    """Kelime <TAB> Yorum formatında Anki / Quizlet çalışma kartı dosyası yazar."""
    written = 0
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            w = (r.get("word") or "").replace("\t", " ").replace("\n", " ").strip()
            c = (r.get("comment") or "").replace("\t", " ").replace("\n", " ").strip()
            if not w or not c:
                continue
            f.write(f"{w}\t{c}\n")
            written += 1
    return written


def _detect_csv_delimiter(sample_lines: List[str]) -> Optional[str]:
    counts = {";": 0, "\t": 0, ",": 0}
    for ln in sample_lines[:10]:
        for d in counts:
            counts[d] += ln.count(d)
    best = max(counts, key=lambda k: counts[k])
    return best if counts[best] > 0 else None


def parse_vocab_text(text: str) -> List[dict]:
    """
    Kullanıcının yapıştırdığı veya CSV/TXT dosyasından okunan kelime listesini ayrıştırır.
    Desteklenen biçimler:
      - CSV: Kelime;Yorum[;Tip;Renk;...]  veya  Word,Comment[,Type,Color,...]
      - Anki/TSV: Kelime<TAB>Yorum
      - Düz metin: Kelime = Yorum  /  Kelime -> Yorum
    Dönüş: [{"word": str, "comment": str, "style": Optional[str], "color_key": Optional[str]}, ...]
    """
    raw_lines = [ln.strip() for ln in (text or "").replace("\r\n", "\n").split("\n")]
    lines = [ln for ln in raw_lines if ln and not ln.lower().startswith("sep=")]
    if not lines:
        return []

    # CSV mi yoksa düz metin (kelime = yorum) mi?
    has_equals = any(("=" in ln or "->" in ln or "=>" in ln) and ";" not in ln and "\t" not in ln for ln in lines[:5])
    entries: List[dict] = []

    if not has_equals:
        delim = _detect_csv_delimiter(lines)
        if delim:
            reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)
            for idx, row in enumerate(reader):
                cells = [c.strip() for c in row]
                if len(cells) < 2:
                    continue
                w, c = cells[0], cells[1]
                if idx == 0 and w.lower() in _HEADER_WORDS and c.lower() in _HEADER_COMMENTS:
                    continue
                if not w or not c:
                    continue
                style_code: Optional[str] = None
                color_key: Optional[str] = None
                for extra in cells[2:5]:
                    if not style_code:
                        s = normalize_style_code(extra)
                        if s:
                            style_code = s
                            continue
                    if not color_key:
                        ck = normalize_color_key(extra)
                        if ck:
                            color_key = ck
                entries.append(
                    {"word": w, "comment": c, "style": style_code, "color_key": color_key}
                )
            if entries:
                return _dedupe_entries(entries)

    # Satır bazlı metin ayrıştırıcı (=, ->, =>, TAB, ;, :)
    for idx, ln in enumerate(lines):
        m = _TEXT_SEP_RE.search(ln)
        if m:
            w = ln[: m.start()].strip()
            c = ln[m.end() :].strip()
        elif ";" in ln:
            parts = [p.strip() for p in ln.split(";")]
            w = parts[0]
            c = parts[1] if len(parts) > 1 else ""
        elif ":" in ln:
            w, c = (p.strip() for p in ln.split(":", 1))
        else:
            continue
        if idx == 0 and w.lower() in _HEADER_WORDS and c.lower() in _HEADER_COMMENTS:
            continue
        if w and c:
            entries.append({"word": w, "comment": c, "style": None, "color_key": None})

    return _dedupe_entries(entries)


def parse_vocab_file(path: str) -> Tuple[str, List[dict]]:
    """CSV veya TXT dosyasını UTF-8 / UTF-8-BOM / cp1254 toleranslı okuyup ayrıştırır."""
    content = ""
    for enc in ("utf-8-sig", "utf-8", "cp1254", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                content = f.read()
            break
        except UnicodeDecodeError:
            continue
    return content, parse_vocab_text(content)


def _dedupe_entries(entries: List[dict]) -> List[dict]:
    """Aynı kelime + yorum çiftini tekrar etmeden sırayı koruyarak temizler."""
    seen = set()
    out: List[dict] = []
    for e in entries:
        key = (e["word"].lower(), e["comment"].lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out
