"""
PDF Toplu Yorum Motoru (standart PDF anotasyonları üretir ve düzenler).
"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import pymupdf

from i18n import ALL_POS_EQUIVALENTS, localize_pos
from word_families import get_word_family, lookup_word_pos, match_turkish_derivative


# Renk paleti (RGB 0..1)
COMMENT_COLORS = {
    "Sarı": (1.0, 0.92, 0.23),
    "Yeşil": (0.55, 0.93, 0.55),
    "Mavi": (0.53, 0.81, 0.98),
    "Pembe": (1.0, 0.68, 0.78),
    "Turuncu": (1.0, 0.72, 0.30),
}

# Anotasyon tipleri
ANNOT_TYPE_HIGHLIGHT = "highlight"
ANNOT_TYPE_UNDERLINE = "underline"
ANNOT_TYPE_STICKY_NOTE = "text"

# Kenar noktalama işaretleri (kelime eşleştirme için)
_PUNCT_STRIP_RE = re.compile(r"^[\W_]+|[\W_]+$", re.UNICODE)
_ALL_POS_TAG_STRINGS = sorted(
    {tg for vals in ALL_POS_EQUIVALENTS.values() for tg in vals},
    key=len,
    reverse=True,
)
_POS_TAG_END_RE = re.compile(
    r"\s*\((" + "|".join(re.escape(s) for s in _ALL_POS_TAG_STRINGS) + r")\)\s*$",
    re.IGNORECASE,
)


def _format_comment_with_pos(comment_text: str, pos_label: Optional[str], pos_tag_lang: str) -> str:
    """Yorumun sonuna sözlükten gelen kelime türünü ekler: ör. 'Yaklaşık (zarf)' veya 'Terim (?)'."""
    base = (comment_text or "").strip()
    if not base or _POS_TAG_END_RE.search(base):
        return base
    tag = localize_pos(pos_label or "?", pos_tag_lang)
    return f"{base} ({tag})"


def _pos_for_rects(
    page: pymupdf.Page,
    rects: List[pymupdf.Rect],
    search_term: str,
    word_family_lang: str,
) -> str:
    """Eşleşen dikdörtgenlerin altındaki gerçek kelimenin türünü yüklü sözlükten bulur (yoksa '?')."""
    parts: List[str] = []
    for r in rects:
        piece = _extract_text_in_rect(page, r)
        if piece:
            parts.append(piece)
    merged: List[str] = []
    for p in parts:
        if merged and len(merged[-1]) >= 2 and merged[-1].endswith(_HYPHEN_CHARS):
            merged[-1] = merged[-1][:-1] + p
        else:
            merged.append(p)
    raw = " ".join(merged).strip()
    cleaned = _strip_punct(raw) or raw
    stem = _apostrophe_stem(cleaned)
    for cand in (cleaned, stem, _strip_punct(search_term) or search_term.strip()):
        if not cand or " " in cand:
            continue
        pos = lookup_word_pos(cand, word_family_lang)
        if pos:
            return pos
    return "?"


def tr_lower(text: str) -> str:
    """Türkçe büyük/küçük harf kurallarına uygun küçültme (İ->i, I->ı)."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def _nfc(text: str) -> str:
    """Birleşik/ayrışık Unicode karakterleri (ör. i + noktalı birleştirici) tek biçime getirir."""
    return unicodedata.normalize("NFC", text)


def _words_equal_ci(a: str, b: str) -> bool:
    """Hem İngilizce (I/i) hem Türkçe (İ/i, I/ı) büyük/küçük harf duyarsız karşılaştırma."""
    a, b = _nfc(a), _nfc(b)
    return a.lower() == b.lower() or tr_lower(a) == tr_lower(b)


class PdfEncryptedError(Exception):
    """PDF şifreli olduğu için işlenemez."""


class PdfReadOnlyError(Exception):
    """PDF dosyası 'Salt okunur' olduğu için üzerine yazılamaz."""


def _open_pdf(path: str) -> pymupdf.Document:
    doc = pymupdf.open(path)
    if doc.needs_pass:
        doc.close()
        raise PdfEncryptedError(
            "Bu PDF parola ile korunuyor. Önce parolayı kaldırıp tekrar deneyin."
        )
    return doc


_APOSTROPHES = ("'", "\u2019", "\u2018", "`")

# 'Ekli/çoğul hallerini de dahil et' seçeneğinde, aranan kelimenin sonuna gelebilecek en fazla harf sayısı
MAX_SUFFIX_LEN = 6

_PAGE_SINGLE_RE = re.compile(r"^\d+$")
_PAGE_RANGE_RE = re.compile(r"^(\d+)\s*[-–]\s*(\d+)$")


def parse_page_range(spec: str, num_pages: int) -> Optional[List[int]]:
    """
    Kullanıcının girdiği sayfa aralığını (1-tabanlı, ör. '1-50' veya '1-5, 10, 15-20')
    sıralı 0-tabanlı sayfa indeks listesine çevirir.
    Boş metin için None döner (tüm sayfalar).
    """
    cleaned = (spec or "").strip()
    if not cleaned:
        return None
    pages: set[int] = set()
    for raw_part in re.split(r"[,;]+", cleaned):
        part = raw_part.strip()
        if not part:
            continue
        if _PAGE_SINGLE_RE.match(part):
            p = int(part)
            if p < 1:
                raise ValueError(f"Geçersiz sayfa numarası: '{part}'")
            if p <= num_pages:
                pages.add(p - 1)
            continue
        m = _PAGE_RANGE_RE.match(part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a < 1 or b < 1 or b < a:
                raise ValueError(f"Geçersiz sayfa aralığı: '{part}'")
            upper = min(b, num_pages)
            for p in range(a, upper + 1):
                pages.add(p - 1)
            continue
        raise ValueError(f"Geçersiz sayfa aralığı: '{part}'")
    return sorted(pages)


def _apostrophe_stem(word: str) -> Optional[str]:
    """Ali'nin / Ali's gibi kelimelerde kesme işaretinden önceki kökü döndürür."""
    for ch in _APOSTROPHES:
        if ch in word:
            stem = word.split(ch, 1)[0]
            if stem:
                return stem
    return None


def _strip_punct(word: str) -> str:
    return _PUNCT_STRIP_RE.sub("", word)


@dataclass
class ExistingComment:
    """PDF içinde önceden bulunan bir yorumu temsil eder."""
    page_index: int  # 0-tabanlı
    page_number: int  # 1-tabanlı
    word_text: str
    comment_text: str
    author: str
    annot_type: str
    color: Optional[Tuple[float, float, float]] = None
    raw_word_text: str = ""
    rect: Optional[Tuple[float, float, float, float]] = None
    source_term: str = ""

    def display_label(self) -> str:
        word_preview = self.word_text if self.word_text else "(metin yok)"
        if len(word_preview) > 28:
            word_preview = word_preview[:25] + "..."
        comment_preview = self.comment_text.replace("\n", " ").strip()
        if len(comment_preview) > 45:
            comment_preview = comment_preview[:42] + "..."
        return f"Sayfa {self.page_number} | \"{word_preview}\" -> {comment_preview}"


@dataclass
class MatchResult:
    """Tek bir eşleşmenin sayfa ve konum bilgisi."""
    page_index: int  # 0-tabanlı
    rects: List[pymupdf.Rect]


@dataclass
class ProcessSummary:
    """İşlem sonucu özeti."""
    total_matches: int
    added_count: int
    skipped_duplicates: int
    pages_affected: List[int]  # 1-tabanlı sayfa numaraları
    pending_tmp_path: Optional[str] = None  # Dosya açık/kilitliyse bekleyen geçici PDF yolu
    words_matched: int = 0
    total_words: int = 0


def _extract_text_in_rect(page: pymupdf.Page, rect: pymupdf.Rect) -> str:
    """
    Belirli bir quad/dikdörtgen içindeki gerçek metni çıkarır.
    Üst satırdan sarkan harf kuyruklarını (p, pp, f, g, j, y, q) veya
    alt satırdan taşan harf uçlarını dikey örtüşme filtresiyle eler.
    """
    try:
        raw = page.get_text("rawdict", clip=rect)
    except Exception:
        return page.get_text("text", clip=rect).strip()

    lines_out: List[str] = []
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            buf: List[str] = []
            prev_x1: Optional[float] = None
            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    c = ch.get("c", "")
                    bbox = ch.get("bbox")
                    if not c or not bbox or len(bbox) != 4:
                        continue
                    cx0, cy0, cx1, cy1 = bbox
                    ch_h = max(1e-3, cy1 - cy0)
                    ch_w = max(1e-3, cx1 - cx0)
                    cy = (cy0 + cy1) * 0.5
                    ov_y = min(cy1, rect.y1) - max(cy0, rect.y0)
                    # Karakterin dikey merkezi kutunun içinde ve yüksekliğinin en az %55'i örtüşmeli
                    if not (rect.y0 <= cy <= rect.y1) or (ov_y / ch_h) < 0.55:
                        continue
                    ov_x = min(cx1, rect.x1) - max(cx0, rect.x0)
                    if c.isspace():
                        if ov_x <= 0:
                            continue
                    else:
                        if ov_x <= 0 or (ov_x / ch_w) < 0.40:
                            continue
                    if (
                        prev_x1 is not None
                        and not c.isspace()
                        and buf
                        and not buf[-1].isspace()
                        and (cx0 - prev_x1) > max(1.5, ch_h * 0.18)
                    ):
                        buf.append(" ")
                    buf.append(c)
                    prev_x1 = cx1
            line_str = "".join(buf).strip()
            if line_str:
                lines_out.append(line_str)

    if lines_out:
        return " ".join(lines_out).strip()
    return page.get_text("text", clip=rect).strip()


def _build_page_lines(
    page: pymupdf.Page,
    clip: Optional[pymupdf.Rect] = None,
) -> List[Tuple[float, float, float, float, List[Tuple[float, float, float, float, str]]]]:
    """
    Sayfadaki metin karakterlerini satır bazında tek seferde çıkarıp önbellekler.
    Aynı sayfada birden fazla anotasyon varken her anotasyon için tekrar rawdict
    çağırmak yerine sayfa başına 1 kez çağrılır (5x-10x hızlanma).
    """
    try:
        raw = page.get_text("rawdict", clip=clip) if clip is not None else page.get_text("rawdict")
    except Exception:
        return []
    lines: List[Tuple[float, float, float, float, List[Tuple[float, float, float, float, str]]]] = []
    for block in raw.get("blocks", ()):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", ()):
            lb = line.get("bbox")
            if not lb or len(lb) != 4:
                continue
            chars: List[Tuple[float, float, float, float, str]] = []
            for span in line.get("spans", ()):
                for ch in span.get("chars", ()):
                    c = ch.get("c", "")
                    b = ch.get("bbox")
                    if c and b and len(b) == 4:
                        chars.append((b[0], b[1], b[2], b[3], c))
            if chars:
                lines.append((lb[0], lb[1], lb[2], lb[3], chars))
    return lines


def _extract_text_from_lines(
    lines: List[Tuple[float, float, float, float, List[Tuple[float, float, float, float, str]]]],
    rect: pymupdf.Rect,
) -> str:
    """Önceden çıkarılmış satır karakter listesinden dikdörtgen içindeki gerçek metni süzer."""
    rx0, ry0, rx1, ry1 = rect.x0, rect.y0, rect.x1, rect.y1
    lines_out: List[str] = []
    for lx0, ly0, lx1, ly1, chars in lines:
        if ly1 < ry0 or ly0 > ry1 or lx1 < rx0 or lx0 > rx1:
            continue
        buf: List[str] = []
        prev_x1: Optional[float] = None
        for cx0, cy0, cx1, cy1, c in chars:
            if cx1 <= rx0 or cx0 >= rx1 or cy1 <= ry0 or cy0 >= ry1:
                continue
            ch_h = cy1 - cy0
            if ch_h < 1e-3:
                ch_h = 1e-3
            cy = (cy0 + cy1) * 0.5
            ov_y = (cy1 if cy1 < ry1 else ry1) - (cy0 if cy0 > ry0 else ry0)
            if not (ry0 <= cy <= ry1) or (ov_y / ch_h) < 0.55:
                continue
            ov_x = (cx1 if cx1 < rx1 else rx1) - (cx0 if cx0 > rx0 else rx0)
            if c.isspace():
                if ov_x <= 0:
                    continue
            else:
                ch_w = cx1 - cx0
                if ch_w < 1e-3:
                    ch_w = 1e-3
                if ov_x <= 0 or (ov_x / ch_w) < 0.40:
                    continue
            if (
                prev_x1 is not None
                and not c.isspace()
                and buf
                and not buf[-1].isspace()
                and (cx0 - prev_x1) > max(1.5, ch_h * 0.18)
            ):
                buf.append(" ")
            buf.append(c)
            prev_x1 = cx1
        if buf:
            line_str = "".join(buf).strip()
            if line_str:
                lines_out.append(line_str)
    return " ".join(lines_out).strip()


def _extract_annot_target_texts(
    page: pymupdf.Page,
    annot: pymupdf.Annot,
    page_lines: Optional[List[Tuple[float, float, float, float, List[Tuple[float, float, float, float, str]]]]] = None,
) -> Tuple[str, str]:
    """
    Bir anotasyonun altındaki metni tek geçişte hem tire birleştirilmiş (word_text)
    hem ham (raw_word_text) biçimde döner.
    """
    annot_type_code = annot.type[0]
    # 8: Highlight, 9: Underline, 10: Squiggly, 11: StrikeOut
    if annot_type_code in (8, 9, 10, 11):
        vertices = annot.vertices
        if vertices and len(vertices) >= 4:
            parts: List[str] = []
            for i in range(0, len(vertices) - 3, 4):
                quad = pymupdf.Quad(vertices[i : i + 4])
                if page_lines is not None:
                    piece = _extract_text_from_lines(page_lines, quad.rect)
                    if not piece:
                        piece = _extract_text_in_rect(page, quad.rect)
                else:
                    piece = _extract_text_in_rect(page, quad.rect)
                if piece:
                    parts.append(piece)
            if parts:
                merged_clean: List[str] = []
                merged_raw: List[str] = []
                for p in parts:
                    if merged_clean and len(merged_clean[-1]) >= 2 and merged_clean[-1].endswith(_HYPHEN_CHARS):
                        merged_clean[-1] = merged_clean[-1][:-1] + p
                        merged_raw[-1] = merged_raw[-1] + p
                    else:
                        merged_clean.append(p)
                        merged_raw.append(p)
                return " ".join(merged_clean).strip(), " ".join(merged_raw).strip()
        if page_lines is not None:
            fallback = _extract_text_from_lines(page_lines, annot.rect) or _extract_text_in_rect(page, annot.rect)
        else:
            fallback = _extract_text_in_rect(page, annot.rect)
        return fallback, fallback

    # 0: Text (Sticky Note) — ikonun hemen yanındaki metni tahmin etmeye çalış
    if annot_type_code == 0:
        expanded = pymupdf.Rect(
            annot.rect.x0 - 40,
            annot.rect.y0 - 6,
            annot.rect.x1 + 40,
            annot.rect.y1 + 6,
        )
        text = page.get_text("text", clip=expanded).strip()
        if text:
            first_line = text.splitlines()[0].strip()[:60]
            return first_line, first_line
    return "", ""


def _extract_annot_target_text(
    page: pymupdf.Page,
    annot: pymupdf.Annot,
    keep_hyphen: bool = False,
    page_lines: Optional[List[Tuple[float, float, float, float, List[Tuple[float, float, float, float, str]]]]] = None,
) -> str:
    """Bir anotasyonun (özellikle vurgu/altı çizili) altındaki metni çıkarır."""
    clean, raw = _extract_annot_target_texts(page, annot, page_lines=page_lines)
    return raw if keep_hyphen else clean


_GENERIC_SUBJECTS = {
    "highlight",
    "underline",
    "text",
    "sticky note",
    "comment",
    "note",
    "squiggly",
    "strikeout",
    "strike-out",
    "freetext",
    "free text",
    "typewriter",
    "vurgu",
    "vurgulu",
    "altı çizili",
    "yapışkan not",
    "not",
}


def get_pdf_page_count(pdf_path: str) -> int:
    """PDF dosyasının toplam sayfa sayısını hızlıca (~1 ms) döner."""
    doc = _open_pdf(pdf_path)
    try:
        return len(doc)
    finally:
        doc.close()


def scan_existing_comments(
    pdf_path: str,
    progress_cb: Optional[Callable[[int], None]] = None,
    pages: Optional[Iterable[int]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> List[ExistingComment]:
    """
    PDF dosyasındaki tüm (veya yalnızca belirtilen 0-tabanlı sayfalardaki) mevcut yorumları tarar.
    Çok anotasyonlu sayfalarda metin katmanını sayfa başına yalnızca 1 kez çıkarır.
    """
    results: List[ExistingComment] = []
    doc = _open_pdf(pdf_path)
    try:
        doc_len = len(doc)
        if pages is not None:
            page_indices = sorted({p for p in pages if 0 <= p < doc_len})
        else:
            page_indices = list(range(doc_len))
        total_to_scan = max(1, len(page_indices))
        step_mod = max(1, total_to_scan // 25)
        if progress_cb:
            progress_cb(5)

        for loop_i, page_idx in enumerate(page_indices):
            if cancel_check and cancel_check():
                return results
            page = doc[page_idx]
            if page.first_annot is not None:
                # Önce yalnızca içeriği dolu anotasyonları topla
                valid_annots = []
                markup_rects: List[pymupdf.Rect] = []
                for annot in page.annots() or ():
                    info = annot.info or {}
                    content = (info.get("content") or "").strip()
                    if not content:
                        continue
                    valid_annots.append((annot, info, content))
                    if annot.type and annot.type[0] in (8, 9, 10, 11):
                        markup_rects.append(annot.rect)

                if valid_annots:
                    page_lines = None
                    if len(markup_rects) >= 2:
                        union = pymupdf.Rect(markup_rects[0])
                        for mr in markup_rects[1:]:
                            union.include_rect(mr)
                        clip_r = pymupdf.Rect(union.x0 - 2, union.y0 - 2, union.x1 + 2, union.y1 + 2)
                        page_lines = _build_page_lines(page, clip=clip_r)

                    for annot, info, content in valid_annots:
                        author = (info.get("title") or "").strip()
                        raw_subj = (info.get("subject") or "").strip()
                        source_term = raw_subj if (raw_subj and raw_subj.lower() not in _GENERIC_SUBJECTS) else ""
                        word_text, raw_word_text = _extract_annot_target_texts(page, annot, page_lines=page_lines)
                        type_name = annot.type[1] if annot.type else "Highlight"
                        colors = annot.colors or {}
                        stroke = colors.get("stroke")
                        rgb: Optional[Tuple[float, float, float]] = None
                        if stroke and len(stroke) == 3:
                            rgb = (float(stroke[0]), float(stroke[1]), float(stroke[2]))
                        ar = annot.rect
                        rect_tuple = (float(ar.x0), float(ar.y0), float(ar.x1), float(ar.y1))

                        results.append(
                            ExistingComment(
                                page_index=page_idx,
                                page_number=page_idx + 1,
                                word_text=word_text,
                                comment_text=content,
                                author=author,
                                annot_type=type_name,
                                color=rgb,
                                raw_word_text=raw_word_text,
                                rect=rect_tuple,
                                source_term=source_term,
                            )
                        )
            if progress_cb and (loop_i % step_mod == 0 or loop_i == len(page_indices) - 1):
                progress_cb(int(((loop_i + 1) / total_to_scan) * 100))
    finally:
        doc.close()
    if progress_cb:
        progress_cb(100)
    return results


def _rects_overlap(r1: pymupdf.Rect, r2: pymupdf.Rect, threshold: float = 0.35) -> bool:
    """İki dikdörtgenin kayda değer ölçüde çakışıp çakışmadığını kontrol eder."""
    inter = r1 & r2
    if inter.is_empty:
        return False
    min_area = min(r1.get_area(), r2.get_area())
    if min_area <= 0:
        return False
    return (inter.get_area() / min_area) >= threshold


_HYPHEN_CHARS = ("-", "\u00ad", "\u2010", "\u2011")


def _build_logical_words(
    raw_words: List[tuple],
) -> List[Tuple[List[str], List[pymupdf.Rect]]]:
    """
    Sayfadaki kelimeleri okuma sırasına dizer ve satır sonunda tire (-) ile
    bölünmüş kelimeleri (ör. 'al-' + alt satırda 'i' -> 'ali') tek mantıksal kelime
    olarak birleştirir.
    Dönüş: [([aday_metin1, aday_metin2, ...], [rect1, ...]), ...]
    """
    words = sorted(raw_words, key=lambda w: (w[5], w[6], w[7]))
    logical: List[Tuple[List[str], List[pymupdf.Rect]]] = []
    i = 0
    n = len(words)
    while i < n:
        w = words[i]
        text = w[4]
        rect = pymupdf.Rect(w[:4])

        # Satır sonunda tire ile bölünmüş kelime kontrolü
        if (
            i + 1 < n
            and len(text) >= 2
            and text.endswith(_HYPHEN_CHARS)
        ):
            nxt = words[i + 1]
            same_line = (nxt[5] == w[5] and nxt[6] == w[6])
            if not same_line:
                joined_no_hyphen = text[:-1] + nxt[4]
                joined_with_hyphen = text + nxt[4]
                logical.append(
                    (
                        [joined_no_hyphen, joined_with_hyphen],
                        [rect, pymupdf.Rect(nxt[:4])],
                    )
                )
                i += 2
                continue

        logical.append(([text], [rect]))
        i += 1
    return logical


def _word_matches_token(cand: str, target: str, case_sensitive: bool, prefix_match: bool) -> bool:
    """Tek bir PDF kelimesi, aranan kelimeyle eşleşiyor mu? (prefix_match: ekli/çoğul hallerine izin)"""
    if case_sensitive:
        if cand == target:
            return True
        return prefix_match and cand.startswith(target) and len(cand) - len(target) <= MAX_SUFFIX_LEN
    if _words_equal_ci(cand, target):
        return True
    if prefix_match and len(cand) > len(target) and len(cand) - len(target) <= MAX_SUFFIX_LEN:
        c, t = _nfc(cand), _nfc(target)
        return c.lower().startswith(t.lower()) or tr_lower(c).startswith(tr_lower(t))
    return False


# Sayfa kelime önbelleği: (abs_path, mtime, size) -> {page_idx: logical_words}
# Aynı PDF üzerinde Önizle -> Ekle veya art arda aramalarda 5-10x hızlanma sağlar.
_WORD_CACHE_KEY: Optional[Tuple[str, float, int]] = None
_WORD_CACHE_PAGES: Dict[int, List[Tuple[List[str], List[pymupdf.Rect]]]] = {}


def _get_pdf_sig(pdf_path: str) -> Optional[Tuple[str, float, int]]:
    try:
        st = os.stat(pdf_path)
        return (os.path.abspath(pdf_path), st.st_mtime, st.st_size)
    except OSError:
        return None


def _get_logical_words_cached(
    page: pymupdf.Page,
    pdf_sig: Optional[Tuple[str, float, int]] = None,
) -> List[Tuple[List[str], List[pymupdf.Rect]]]:
    global _WORD_CACHE_KEY, _WORD_CACHE_PAGES
    if pdf_sig is None:
        return _build_logical_words(page.get_text("words"))
    if _WORD_CACHE_KEY != pdf_sig:
        _WORD_CACHE_KEY = pdf_sig
        _WORD_CACHE_PAGES = {}
    pno = page.number
    cached = _WORD_CACHE_PAGES.get(pno)
    if cached is not None:
        return cached
    built = _build_logical_words(page.get_text("words"))
    _WORD_CACHE_PAGES[pno] = built
    return built


def _find_matches_on_page(
    page: pymupdf.Page,
    search_term: str,
    case_sensitive: bool = False,
    whole_word: bool = True,
    prefix_match: bool = False,
    pdf_sig: Optional[Tuple[str, float, int]] = None,
) -> List[List[pymupdf.Rect]]:
    """
    Sayfadaki tüm eşleşmeleri döner.
    Her eşleşme, bir veya daha fazla pymupdf.Rect listesidir.
    Satır sonunda tireyle bölünmüş kelimeleri (ör. al-\\ni) de yakalar.
    """
    cleaned_term = search_term.strip()
    if not cleaned_term:
        return []

    if whole_word:
        raw_tokens = cleaned_term.split()
        target_tokens = [_strip_punct(t) or t for t in raw_tokens]

        logical_words = _get_logical_words_cached(page, pdf_sig)
        n_target = len(target_tokens)
        matches: List[List[pymupdf.Rect]] = []
        i = 0
        while i <= len(logical_words) - n_target:
            matched = True
            for j in range(n_target):
                candidates = logical_words[i + j][0]
                token_matched = False
                expanded: List[str] = []
                for cand in candidates:
                    expanded.append(cand)
                    stem = _apostrophe_stem(cand)
                    if stem:
                        expanded.append(stem)
                for cand in expanded:
                    w_clean = _strip_punct(cand) or cand
                    is_last = j == n_target - 1
                    if _word_matches_token(
                        w_clean, target_tokens[j], case_sensitive, prefix_match and is_last
                    ):
                        token_matched = True
                        break
                if not token_matched:
                    matched = False
                    break
            if matched:
                rects: List[pymupdf.Rect] = []
                for j in range(n_target):
                    rects.extend(logical_words[i + j][1])
                matches.append(rects)
                i += n_target
            else:
                i += 1
        return matches

    # Alt dize (substring) araması: PyMuPDF search_for + satır sonu tireli kelime desteği
    variants = [cleaned_term]
    if not case_sensitive:
        en_l = cleaned_term.lower()
        en_u = cleaned_term.upper()
        tr_l = tr_lower(cleaned_term)
        tr_u = cleaned_term.replace("i", "İ").replace("ı", "I").upper()
        tr_title = tr_u[:1] + tr_l[1:] if tr_l else ""
        en_title = en_u[:1] + en_l[1:] if en_l else ""
        for v in (en_l, en_u, en_title, tr_l, tr_u, tr_title):
            if v and v not in variants:
                variants.append(v)

    found_groups: List[List[pymupdf.Rect]] = []
    flat_rects: List[pymupdf.Rect] = []
    for variant in variants:
        rects = page.search_for(variant)
        for r in rects:
            if case_sensitive:
                extracted = page.get_text("text", clip=r).strip()
                if cleaned_term not in extracted:
                    continue
            if not any(_rects_overlap(r, existing, threshold=0.6) for existing in flat_rects):
                flat_rects.append(r)
                found_groups.append([r])

    # Satır sonunda tireyle bölünmüş tek kelimelerin içinde alt dize geçiyorsa onları da ekle
    if " " not in cleaned_term:
        logical_words = _get_logical_words_cached(page, pdf_sig)
        target_l = cleaned_term if case_sensitive else cleaned_term.lower()
        target_tr = cleaned_term if case_sensitive else tr_lower(cleaned_term)
        for candidates, rects in logical_words:
            if len(rects) < 2:
                continue  # Sadece satır sonu bölünmüş kelimeleri kontrol et
            hit = False
            for cand in candidates:
                if case_sensitive:
                    if cleaned_term in cand:
                        hit = True
                        break
                else:
                    if target_l in cand.lower() or target_tr in tr_lower(cand):
                        hit = True
                        break
            if hit and not any(_rects_overlap(rects[0], ex, threshold=0.5) for ex in flat_rects):
                flat_rects.extend(rects)
                found_groups.append(rects)

    return found_groups


def _find_family_matches_on_page(
    page: pymupdf.Page,
    family_map: Dict[str, str],
    existing_matches: List[List[pymupdf.Rect]],
    search_term: str = "",
    word_family_lang: str = "en",
    pdf_sig: Optional[Tuple[str, float, int]] = None,
) -> List[Tuple[List[pymupdf.Rect], str, str]]:
    """
    Sayfada kelime ailesi türevlerini arar (WordNet sözlüğü veya Türkçe yapım ekleri).
    Dönüş: [(rects, pos_label, eslesen_kelime_kucuk), ...]
    """
    is_tr = word_family_lang == "tr" and bool(search_term.strip())
    if not family_map and not is_tr:
        return []

    existing_rects = [r for grp in existing_matches for r in grp]
    logical_words = _get_logical_words_cached(page, pdf_sig)
    results: List[Tuple[List[pymupdf.Rect], str, str]] = []

    for candidates, rects in logical_words:
        if any(_rects_overlap(rects[0], ex, threshold=0.4) for ex in existing_rects):
            continue
        matched_form: Optional[str] = None
        matched_pos: Optional[str] = None
        for cand in candidates:
            probes = [cand]
            stem = _apostrophe_stem(cand)
            if stem:
                probes.append(stem)
            for p in probes:
                cleaned_p = _nfc(_strip_punct(p) or p)
                if is_tr:
                    pos = match_turkish_derivative(search_term, cleaned_p)
                    if pos:
                        matched_form = tr_lower(cleaned_p)
                        matched_pos = pos
                        break
                else:
                    key = cleaned_p.lower()
                    if key in family_map:
                        matched_form = key
                        matched_pos = family_map[key]
                        break
            if matched_pos:
                break
        if matched_pos and matched_form:
            results.append((rects, matched_pos, matched_form))
            existing_rects.extend(rects)

    return results


def preview_matches(
    pdf_path: str,
    search_term: str,
    case_sensitive: bool = False,
    whole_word: bool = True,
    prefix_match: bool = False,
    include_word_family: bool = False,
    word_family_lang: str = "en",
    page_range: str = "",
) -> Tuple[int, List[Tuple[int, int]]]:
    """
    PDF üzerinde eşleşmeleri önizler.
    Dönüş: (toplam_eşleşme, [(sayfa_no_1tabanlı, o_sayfadaki_adet), ...])
    """
    total, per_page, _ = preview_matches_with_family(
        pdf_path,
        search_term,
        case_sensitive=case_sensitive,
        whole_word=whole_word,
        prefix_match=prefix_match,
        include_word_family=include_word_family,
        word_family_lang=word_family_lang,
        page_range=page_range,
    )
    return total, per_page


def choose_worker_count(num_pages: int) -> int:
    """Sayfa sayısına göre en verimli paralel parça sayısını dinamik seçer."""
    max_cpu = min(6, os.cpu_count() or 4)
    if num_pages < 120 or max_cpu <= 1:
        return 1
    if num_pages < 250:
        return min(2, max_cpu)
    if num_pages < 450:
        return min(4, max_cpu)
    return max_cpu


def _scan_page_range_worker(args: tuple) -> List[Tuple[int, List[Tuple[float, float, float, float]], Optional[str], Optional[str]]]:
    """
    Paralel işlem işçisi: belirtilen sayfa indekslerini salt-okunur tarar ve
    sadece saf (picklable) koordinat demetlerini döner.
    Dönüş: [(page_idx, [(x0,y0,x1,y1), ...], pos_label_or_None, form_or_None), ...]
    """
    (
        pdf_path,
        page_indices,
        search_term,
        case_sensitive,
        whole_word,
        prefix_match,
        family_map,
        include_word_family,
        word_family_lang,
    ) = args
    doc = pymupdf.open(pdf_path)
    out: List[Tuple[int, List[Tuple[float, float, float, float]], Optional[str], Optional[str]]] = []
    try:
        for page_idx in page_indices:
            page = doc[page_idx]
            matches = _find_matches_on_page(
                page,
                search_term,
                case_sensitive=case_sensitive,
                whole_word=whole_word,
                prefix_match=prefix_match,
            )
            for rects in matches:
                p_lbl = (
                    _pos_for_rects(page, rects, search_term, word_family_lang)
                    if include_word_family
                    else None
                )
                out.append((page_idx, [(r.x0, r.y0, r.x1, r.y1) for r in rects], p_lbl, None))
            if include_word_family:
                fam_matches = _find_family_matches_on_page(
                    page, family_map, matches, search_term, word_family_lang
                )
                for rects, pos_label, form in fam_matches:
                    out.append(
                        (page_idx, [(r.x0, r.y0, r.x1, r.y1) for r in rects], pos_label, form)
                    )
    finally:
        doc.close()
    return out


def _collect_matches_parallel(
    pdf_path: str,
    num_pages: int,
    search_term: str,
    case_sensitive: bool,
    whole_word: bool,
    prefix_match: bool,
    family_map: Dict[str, str],
    workers: Optional[int] = None,
    include_word_family: bool = False,
    word_family_lang: str = "en",
    page_indices: Optional[List[int]] = None,
) -> Dict[int, List[Tuple[List[pymupdf.Rect], Optional[str], Optional[str]]]]:
    """
    Sayfa sayısına göre PDF'i dinamik olarak 2/4/6 parçaya bölüp paralel tarar.
    Dönüş: {page_idx: [(rects, pos_label_or_None, form_or_None), ...]}
    """
    all_pages = page_indices if page_indices is not None else list(range(num_pages))
    total_to_scan = len(all_pages)
    if total_to_scan == 0:
        return {}
    n_workers = workers if workers is not None else choose_worker_count(total_to_scan)
    n_workers = max(1, min(n_workers, total_to_scan))
    chunk = (total_to_scan + n_workers - 1) // n_workers
    tasks = []
    for start in range(0, total_to_scan, chunk):
        slice_pages = all_pages[start : start + chunk]
        tasks.append(
            (
                pdf_path,
                slice_pages,
                search_term,
                case_sensitive,
                whole_word,
                prefix_match,
                family_map,
                include_word_family,
                word_family_lang,
            )
        )

    by_page: Dict[int, List[Tuple[List[pymupdf.Rect], Optional[str], Optional[str]]]] = {}
    with ProcessPoolExecutor(max_workers=n_workers) as executor:
        for batch in executor.map(_scan_page_range_worker, tasks):
            for page_idx, rect_tuples, pos_label, form in batch:
                rects = [pymupdf.Rect(t) for t in rect_tuples]
                by_page.setdefault(page_idx, []).append((rects, pos_label, form))
    return by_page


def preview_matches_with_family(
    pdf_path: str,
    search_term: str,
    case_sensitive: bool = False,
    whole_word: bool = True,
    prefix_match: bool = False,
    include_word_family: bool = False,
    word_family_lang: str = "en",
    page_range: str = "",
    progress_cb: Optional[Callable[[int], None]] = None,
) -> Tuple[int, List[Tuple[int, int]], Dict[str, Tuple[str, int]]]:
    """
    PDF üzerinde eşleşmeleri ve varsa bulunan kelime ailesi türevlerini önizler.
    Büyük PDF'lerde (>=120 sayfa) otomatik paralel tarama kullanır.
    Dönüş: (toplam, [(sayfa, adet)], {turev_kelime: (pos_etiketi, adet)})
    """
    doc = _open_pdf(pdf_path)
    num_pages = len(doc)
    try:
        target_pages = parse_page_range(page_range, num_pages)
    except Exception:
        doc.close()
        raise
    scan_pages = target_pages if target_pages is not None else list(range(num_pages))
    family_map = get_word_family(search_term, word_family_lang) if include_word_family else {}
    total = 0
    per_page: List[Tuple[int, int]] = []
    family_hits: Dict[str, Tuple[str, int]] = {}
    if not scan_pages:
        doc.close()
        if progress_cb:
            progress_cb(100)
        return total, per_page, family_hits
    if progress_cb:
        progress_cb(5)

    if choose_worker_count(len(scan_pages)) > 1:
        doc.close()
        try:
            by_page = _collect_matches_parallel(
                pdf_path,
                num_pages,
                search_term,
                case_sensitive,
                whole_word,
                prefix_match,
                family_map,
                include_word_family=include_word_family,
                word_family_lang=word_family_lang,
                page_indices=scan_pages,
            )
            for page_idx in sorted(by_page):
                items = by_page[page_idx]
                for _rects, pos_label, form in items:
                    if pos_label and form:
                        prev = family_hits.get(form)
                        family_hits[form] = (pos_label, (prev[1] if prev else 0) + 1)
                total += len(items)
                per_page.append((page_idx + 1, len(items)))
            if progress_cb:
                progress_cb(100)
            return total, per_page, family_hits
        except Exception:
            # Paralel süreç başlatılamazsa tek işlemle güvenle devam et
            doc = _open_pdf(pdf_path)

    try:
        pdf_sig = _get_pdf_sig(pdf_path)
        total_scan = max(1, len(scan_pages))
        step = max(1, total_scan // 25)
        for pos, page_idx in enumerate(scan_pages):
            page = doc[page_idx]
            matches = _find_matches_on_page(
                page,
                search_term,
                case_sensitive=case_sensitive,
                whole_word=whole_word,
                prefix_match=prefix_match,
                pdf_sig=pdf_sig,
            )
            fam_matches = (
                _find_family_matches_on_page(
                    page, family_map, matches, search_term, word_family_lang, pdf_sig=pdf_sig
                )
                if include_word_family
                else []
            )
            for _rects, pos_label, form in fam_matches:
                prev = family_hits.get(form)
                family_hits[form] = (pos_label, (prev[1] if prev else 0) + 1)

            count = len(matches) + len(fam_matches)
            if count:
                total += count
                per_page.append((page_idx + 1, count))
            if progress_cb and (pos % step == 0 or pos == total_scan - 1):
                progress_cb(int(((pos + 1) / total_scan) * 100))
    finally:
        doc.close()
    return total, per_page, family_hits


def _has_duplicate_comment(
    page: pymupdf.Page,
    target_rects: List[pymupdf.Rect],
    comment_text: str,
) -> bool:
    """Aynı bölgede aynı yoruma sahip mevcut bir anotasyon olup olmadığını kontrol eder."""
    annots = page.annots()
    if not annots:
        return False

    norm_comment = comment_text.strip()
    union_rect = pymupdf.Rect(target_rects[0])
    for r in target_rects[1:]:
        union_rect |= r

    # Sticky note (Text) anotasyonları için biraz tolerans payı
    expanded_union = pymupdf.Rect(
        union_rect.x0 - 14,
        union_rect.y0 - 14,
        union_rect.x1 + 14,
        union_rect.y1 + 14,
    )

    for annot in annots:
        info = annot.info or {}
        existing_content = (info.get("content") or "").strip()
        if existing_content != norm_comment:
            continue
        is_sticky_note = bool(annot.type and annot.type[0] == 0)
        if is_sticky_note:
            if annot.rect.intersects(expanded_union):
                return True
        else:
            if _rects_overlap(annot.rect, union_rect, threshold=0.25):
                return True
    return False


def apply_comments_to_pdf(
    input_pdf: str,
    output_pdf: str,
    search_term: str,
    comment_text: str,
    annot_style: str = ANNOT_TYPE_HIGHLIGHT,
    color_rgb: Tuple[float, float, float] = COMMENT_COLORS["Sarı"],
    author: str = "",
    case_sensitive: bool = False,
    whole_word: bool = True,
    skip_duplicates: bool = True,
    defer_if_locked: bool = True,
    prefix_match: bool = False,
    include_word_family: bool = False,
    word_family_lang: str = "en",
    pos_tag_lang: str = "tr",
    page_range: str = "",
    progress_cb: Optional[Callable[[int], None]] = None,
) -> ProcessSummary:
    """
    Aranan kelime/ifadenin geçtiği her yere PDF yorumu ekler.
    Hedef dosya o sırada başka bir programda açıksa (kilitliyse) ve defer_if_locked=True ise,
    programı kapatmadan veya hata vermeden güncellenmiş PDF'i geçici dosyada hazır tutar
    (summary.pending_tmp_path).
    """
    if os.path.exists(output_pdf) and not os.access(output_pdf, os.W_OK):
        raise PdfReadOnlyError(
            "PDF dosyası 'Salt okunur'. Dosyaya sağ tıklayıp Özellikler'den "
            "'Salt okunur' işaretini kaldırın."
        )
    doc = _open_pdf(input_pdf)
    num_pages = len(doc)
    try:
        target_pages = parse_page_range(page_range, num_pages)
    except Exception:
        doc.close()
        raise
    scan_pages = target_pages if target_pages is not None else list(range(num_pages))
    if not scan_pages:
        doc.close()
        if progress_cb:
            progress_cb(100)
        return ProcessSummary(0, 0, 0, [], None)
    family_map = get_word_family(search_term, word_family_lang) if include_word_family else {}
    total_matches = 0
    added_count = 0
    skipped_duplicates = 0
    pages_affected: List[int] = []
    pending_tmp_path: Optional[str] = None

    if progress_cb:
        progress_cb(5)
    # Büyük PDF'lerde (>=120 sayfa) koordinatları paralel tara, sonra tek seferde yaz
    parallel_hits: Optional[Dict[int, List[Tuple[List[pymupdf.Rect], Optional[str], Optional[str]]]]] = None
    if choose_worker_count(len(scan_pages)) > 1:
        try:
            parallel_hits = _collect_matches_parallel(
                input_pdf,
                num_pages,
                search_term,
                case_sensitive,
                whole_word,
                prefix_match,
                family_map,
                include_word_family=include_word_family,
                word_family_lang=word_family_lang,
                page_indices=scan_pages,
            )
            if progress_cb:
                progress_cb(65)
        except Exception:
            parallel_hits = None

    try:
        pdf_sig = _get_pdf_sig(input_pdf)
        page_indices = sorted(parallel_hits) if parallel_hits is not None else scan_pages
        total_steps = max(1, len(page_indices))
        step_mod = max(1, total_steps // 25)
        for idx_pos, page_idx in enumerate(page_indices):
            page = doc[page_idx]
            if parallel_hits is not None:
                page_items: List[Tuple[List[pymupdf.Rect], str]] = [
                    (
                        rects,
                        _format_comment_with_pos(comment_text, pos_label, pos_tag_lang)
                        if include_word_family
                        else comment_text,
                    )
                    for rects, pos_label, _form in parallel_hits[page_idx]
                ]
            else:
                matches = _find_matches_on_page(
                    page,
                    search_term,
                    case_sensitive=case_sensitive,
                    whole_word=whole_word,
                    prefix_match=prefix_match,
                    pdf_sig=pdf_sig,
                )
                fam_matches = (
                    _find_family_matches_on_page(
                        page, family_map, matches, search_term, word_family_lang, pdf_sig=pdf_sig
                    )
                    if include_word_family
                    else []
                )
                if not matches and not fam_matches:
                    continue
                if include_word_family:
                    page_items = [
                        (
                            rects,
                            _format_comment_with_pos(
                                comment_text,
                                _pos_for_rects(page, rects, search_term, word_family_lang),
                                pos_tag_lang,
                            ),
                        )
                        for rects in matches
                    ]
                    for rects, pos_label, _form in fam_matches:
                        page_items.append(
                            (rects, _format_comment_with_pos(comment_text, pos_label, pos_tag_lang))
                        )
                else:
                    page_items = [(rects, comment_text) for rects in matches]

            page_added = False
            for rects, item_comment in page_items:
                total_matches += 1
                if skip_duplicates and _has_duplicate_comment(page, rects, item_comment):
                    skipped_duplicates += 1
                    continue

                if annot_style == ANNOT_TYPE_UNDERLINE:
                    annot = page.add_underline_annot(rects)
                elif annot_style == ANNOT_TYPE_STICKY_NOTE:
                    # Kelimenin sağ üst köşesine yapışkan not ekle
                    anchor = pymupdf.Point(rects[-1].x1 + 2, rects[-1].y0)
                    annot = page.add_text_annot(anchor, item_comment, icon="Comment")
                else:
                    # Varsayılan: Vurgulu yorum (Highlight + Not)
                    annot = page.add_highlight_annot(rects)

                annot.set_info(
                    content=item_comment,
                    title=author,
                    subject=search_term.strip(),
                )
                annot.set_colors(stroke=color_rgb)
                annot.update()

                added_count += 1
                page_added = True

            if page_added:
                pages_affected.append(page_idx + 1)
            if progress_cb and (idx_pos % step_mod == 0 or idx_pos == total_steps - 1):
                base_pct = 65 if parallel_hits is not None else 5
                span = 90 - base_pct
                progress_cb(base_pct + int(((idx_pos + 1) / total_steps) * span))

        # Hiç yeni yorum eklenmediyse dosyaya dokunma (gereksiz yeniden yazma ve kayıp riski yok)
        if added_count == 0:
            if progress_cb:
                progress_cb(100)
            return ProcessSummary(
                total_matches=total_matches,
                added_count=0,
                skipped_duplicates=skipped_duplicates,
                pages_affected=[],
                pending_tmp_path=None,
            )

        # Kaydet: geçici dosyaya yaz, sonra hedef dosyanın üzerine koy
        if progress_cb:
            progress_cb(94)
        target_dir = str(Path(output_pdf).parent)
        fd, tmp_path = tempfile.mkstemp(suffix=".pdf", prefix=".tmp_yorum_", dir=target_dir)
        os.close(fd)
        try:
            doc.save(tmp_path, garbage=1, deflate=True)
            doc.close()
            doc = None  # finally bloğunda tekrar kapatma
            try:
                os.replace(tmp_path, output_pdf)
            except PermissionError:
                if defer_if_locked:
                    # Dosya şu an açık/kilitli: programı kapatmadan geçici dosyayı sakla
                    pending_tmp_path = tmp_path
                else:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                    raise
        except Exception:
            if pending_tmp_path is None and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
    finally:
        if doc is not None:
            doc.close()

    if progress_cb:
        progress_cb(100)
    return ProcessSummary(
        total_matches=total_matches,
        added_count=added_count,
        skipped_duplicates=skipped_duplicates,
        pages_affected=pages_affected,
        pending_tmp_path=pending_tmp_path,
    )


def _save_doc_with_defer(doc: pymupdf.Document, output_pdf: str, defer_if_locked: bool) -> Optional[str]:
    """
    Belgeyi önce geçici dosyaya yazar, sonra hedefin üzerine koyar. Kapatır.
    Hedef kilitliyse ve defer_if_locked=True ise geçici dosyanın yolunu döner (bekleyen kayıt).
    """
    target_dir = str(Path(output_pdf).parent)
    fd, tmp_path = tempfile.mkstemp(suffix=".pdf", prefix=".tmp_yorum_", dir=target_dir)
    os.close(fd)
    pending: Optional[str] = None
    try:
        doc.save(tmp_path, garbage=1, deflate=True)
        doc.close()
        try:
            os.replace(tmp_path, output_pdf)
        except PermissionError:
            if not defer_if_locked:
                raise
            pending = tmp_path
    finally:
        if pending is None and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return pending


def _norm_target(text: str) -> str:
    """Bir anotasyonun altındaki kelimeyi karşılaştırma için normalize eder."""
    cleaned = " ".join(_nfc(text or "").split())
    return _strip_punct(cleaned) or cleaned


def _annot_style_code(annot: pymupdf.Annot) -> str:
    """PyMuPDF anotasyonunun stil kodunu döner (highlight, underline, text veya ham isim)."""
    code = annot.type[0] if annot.type else -1
    if code == 8:
        return ANNOT_TYPE_HIGHLIGHT
    if code == 9:
        return ANNOT_TYPE_UNDERLINE
    if code == 0:
        return ANNOT_TYPE_STICKY_NOTE
    return (annot.type[1] if annot.type else "unknown").lower()


def _annot_quads_or_rects(
    page: pymupdf.Page,
    annot: pymupdf.Annot,
    word_hint: Optional[str] = None,
) -> List[pymupdf.Rect]:
    """Bir anotasyonu Highlight/Underline'a çevirmek için hedef dikdörtgenleri çıkarır."""
    vertices = annot.vertices
    if vertices and len(vertices) >= 4:
        rects: List[pymupdf.Rect] = []
        for i in range(0, len(vertices) - 3, 4):
            rects.append(pymupdf.Quad(vertices[i : i + 4]).rect)
        if rects:
            return rects

    # Sticky Note (Text) anotasyonunu Highlight/Underline'a çevirirken yakındaki hedef kelimeyi bul
    if annot.type and annot.type[0] == 0 and word_hint:
        matches = _find_matches_on_page(page, word_hint, case_sensitive=False, whole_word=True)
        if matches:
            anchor = annot.rect
            best_rects = min(
                matches,
                key=lambda rs: (
                    (rs[-1].x1 - anchor.x0) ** 2 + (rs[-1].y0 - anchor.y0) ** 2
                ),
            )
            dist = ((best_rects[-1].x1 - anchor.x0) ** 2 + (best_rects[-1].y0 - anchor.y0) ** 2) ** 0.5
            if dist <= 120:
                return best_rects

    return [annot.rect]


def color_name_from_rgb(rgb: Optional[Tuple[float, float, float]]) -> str:
    """RGB (0..1) rengine en yakın Türkçe renk adını döner."""
    if not rgb or len(rgb) != 3:
        return "Diğer"
    best_name = "Diğer"
    best_dist = 999.0
    for name, ref in COMMENT_COLORS.items():
        dist = ((rgb[0] - ref[0]) ** 2 + (rgb[1] - ref[1]) ** 2 + (rgb[2] - ref[2]) ** 2) ** 0.5
        if dist < best_dist:
            best_dist = dist
            best_name = name
    return best_name if best_dist <= 0.45 else "Diğer"


def _colors_close(c1: Optional[Tuple[float, float, float]], c2: Tuple[float, float, float]) -> bool:
    if not c1 or len(c1) != 3:
        return False
    return (
        abs(c1[0] - c2[0]) < 0.03
        and abs(c1[1] - c2[1]) < 0.03
        and abs(c1[2] - c2[2]) < 0.03
    )


def _recreate_annot_with_style(
    page: pymupdf.Page,
    annot: pymupdf.Annot,
    new_style: str,
    new_content: str,
    word_hint: Optional[str] = None,
    new_color: Optional[Tuple[float, float, float]] = None,
) -> None:
    """Mevcut anotasyonu koruyarak yeni tipe (Highlight / Underline / Sticky Note) dönüştürür."""
    info = annot.info or {}
    author = (info.get("title") or "").strip()
    subject = (info.get("subject") or "").strip()
    if new_color and len(new_color) == 3:
        color_rgb = (float(new_color[0]), float(new_color[1]), float(new_color[2]))
    else:
        colors = annot.colors or {}
        stroke = colors.get("stroke")
        color_rgb = (
            (float(stroke[0]), float(stroke[1]), float(stroke[2]))
            if stroke and len(stroke) == 3
            else COMMENT_COLORS["Sarı"]
        )

    if new_style == ANNOT_TYPE_STICKY_NOTE:
        anchor = pymupdf.Point(annot.rect.x1 + 2, annot.rect.y0)
        new_annot = page.add_text_annot(anchor, new_content, icon="Comment")
    else:
        rects = _annot_quads_or_rects(page, annot, word_hint=word_hint)
        if new_style == ANNOT_TYPE_UNDERLINE:
            new_annot = page.add_underline_annot(rects)
        else:
            new_annot = page.add_highlight_annot(rects)

    new_annot.set_info(content=new_content, title=author, subject=subject)
    new_annot.set_colors(stroke=color_rgb)
    new_annot.update()
    page.delete_annot(annot)


def replace_comments_batch(
    input_pdf: str,
    output_pdf: str,
    items: List[dict],
    case_sensitive: bool = False,
    defer_if_locked: bool = True,
    progress_cb: Optional[Callable[[int], None]] = None,
) -> ProcessSummary:
    """
    PDF'teki mevcut yorumların metnini ve/veya tipini toplu değiştirir (tek açma/kaydetme ile).
    Her item: {
        "old": eski_yorum,
        "new": yeni_yorum,
        "partial": bool,
        "word": opsiyonel_kelime,
        "old_style": opsiyonel_eski_tip,
        "new_style": opsiyonel_yeni_tip ("highlight" | "underline" | "text" | None),
    }
    Dönüş: total_matches = bulunan yorum sayısı, added_count = değiştirilen yorum sayısı.
    """
    prepared = []
    flags = 0 if case_sensitive else re.IGNORECASE
    for it in items:
        old_clean = (it.get("old") or "").strip()
        is_delete = bool(it.get("delete", False))
        new_clean = (it.get("new") or "").strip()
        if not old_clean:
            raise ValueError("Değiştirilecek eski yorum metni boş olamaz.")
        if not is_delete and not new_clean:
            raise ValueError("Yeni yorum metni boş olamaz.")
        old_style = (it.get("old_style") or "").strip().lower() or None
        new_style = (it.get("new_style") or "").strip().lower() or None
        raw_color = it.get("new_color")
        new_color: Optional[Tuple[float, float, float]] = (
            (float(raw_color[0]), float(raw_color[1]), float(raw_color[2]))
            if raw_color and len(raw_color) == 3
            else None
        )
        word_norm = _norm_target(it["word"]) if it.get("word") else None
        inc_fam = bool(it.get("include_word_family", False)) and bool(word_norm)
        fam_lang = (it.get("word_family_lang") or "en").strip().lower()
        pos_lang = (it.get("pos_tag_lang") or "tr").strip().lower()
        fam_map = get_word_family(word_norm, fam_lang) if (inc_fam and word_norm and fam_lang != "tr") else {}
        target_page = it.get("page_index")
        raw_rect = it.get("rect")
        target_rect = (
            pymupdf.Rect(raw_rect[0], raw_rect[1], raw_rect[2], raw_rect[3])
            if raw_rect and len(raw_rect) == 4
            else None
        )
        prepared.append(
            (
                re.compile(re.escape(_nfc(old_clean)), flags),
                _nfc(old_clean),
                new_clean,
                bool(it.get("partial", False)),
                word_norm,
                old_style,
                new_style,
                new_color,
                is_delete,
                inc_fam,
                fam_lang,
                fam_map,
                pos_lang,
                target_page,
                target_rect,
            )
        )
    if not prepared:
        raise ValueError("Değiştirilecek bir yorum seçilmedi.")

    if os.path.exists(output_pdf) and not os.access(output_pdf, os.W_OK):
        raise PdfReadOnlyError(
            "PDF dosyası 'Salt okunur'. Dosyaya sağ tıklayıp Özellikler'den "
            "'Salt okunur' işaretini kaldırın."
        )

    doc = _open_pdf(input_pdf)
    found = 0
    changed = 0
    pages_affected: List[int] = []
    pending_tmp_path: Optional[str] = None
    try:
        # Sayfa bazlı hedefleme varsa tüm 1400 sayfayı değil yalnızca ilgili sayfaları gez
        items_by_page: Dict[int, list] = {}
        global_items: list = []
        for entry in prepared:
            tp_idx = entry[13]
            if tp_idx is not None:
                items_by_page.setdefault(int(tp_idx), []).append(entry)
            else:
                global_items.append(entry)

        if global_items:
            visit_pages = list(range(len(doc)))
        else:
            visit_pages = sorted(p for p in items_by_page if 0 <= p < len(doc))

        total_pg = max(1, len(visit_pages))
        step_mod = max(1, total_pg // 25)
        if progress_cb:
            progress_cb(5)
        for loop_i, page_idx in enumerate(visit_pages):
            page = doc[page_idx]
            if page.first_annot is None:
                if progress_cb and (loop_i % step_mod == 0 or loop_i == total_pg - 1):
                    progress_cb(5 + int(((loop_i + 1) / total_pg) * 85))
                continue
            annots = list(page.annots() or [])
            if not annots:
                if progress_cb and (loop_i % step_mod == 0 or loop_i == total_pg - 1):
                    progress_cb(5 + int(((loop_i + 1) / total_pg) * 85))
                continue
            page_items = (global_items + items_by_page.get(page_idx, [])) if global_items else items_by_page.get(page_idx, [])
            page_lines_loaded = False
            page_lines = None
            page_changed = False
            for annot in annots:
                original = (annot.info or {}).get("content") or ""
                if not _nfc(original).strip():
                    continue
                current = _nfc(original)
                cur_style = _annot_style_code(annot)
                cur_stroke = (annot.colors or {}).get("stroke")
                cur_rgb: Optional[Tuple[float, float, float]] = (
                    (float(cur_stroke[0]), float(cur_stroke[1]), float(cur_stroke[2]))
                    if cur_stroke and len(cur_stroke) == 3
                    else None
                )
                target_norm: Optional[str] = None
                matched_any = False
                desired_style: Optional[str] = None
                desired_color: Optional[Tuple[float, float, float]] = None
                should_delete = False
                matched_word_hint: Optional[str] = None

                for (
                    pattern,
                    old_clean,
                    new_clean,
                    partial,
                    word,
                    old_style,
                    new_style,
                    new_color,
                    is_delete,
                    inc_fam,
                    fam_lang,
                    fam_map,
                    pos_lang,
                    target_page,
                    target_rect,
                ) in page_items:
                    if target_page is not None and page_idx != target_page:
                        continue
                    if target_rect is not None and not _rects_overlap(annot.rect, target_rect, threshold=0.5):
                        continue
                    if old_style is not None and cur_style != old_style:
                        continue

                    # Önce ucuz yorum metni kontrolü — uyuşmuyorsa sayfa metni (rawdict) hiç çıkarılmaz!
                    stripped_cur = current.strip()
                    old_base = ""
                    new_base = ""
                    if partial:
                        if not pattern.search(current):
                            continue
                    elif not inc_fam:
                        if pattern.fullmatch(stripped_cur) is None:
                            continue
                    else:
                        old_base = _POS_TAG_END_RE.sub("", old_clean).strip() or old_clean
                        new_base = _POS_TAG_END_RE.sub("", new_clean).strip() or new_clean
                        m_pre = _POS_TAG_END_RE.search(stripped_cur)
                        cur_pre = stripped_cur[: m_pre.start()].strip() if m_pre else stripped_cur
                        if not (pattern.fullmatch(stripped_cur) or _words_equal_ci(cur_pre, old_base)):
                            continue

                    fam_pos: Optional[str] = None
                    if word is not None:
                        if target_norm is None:
                            if not page_lines_loaded and len(annots) >= 3:
                                page_lines_loaded = True
                                page_lines = _build_page_lines(page)
                            target_norm = _norm_target(
                                _extract_annot_target_text(page, annot, page_lines=page_lines)
                            )
                        if not _words_equal_ci(target_norm, word):
                            if not inc_fam:
                                continue
                            if fam_lang == "tr":
                                fam_pos = match_turkish_derivative(word, target_norm)
                            else:
                                fam_pos = fam_map.get(target_norm.lower())
                            if not fam_pos:
                                continue

                    if partial:
                        if not is_delete:
                            current = pattern.sub(lambda _m, n=new_clean: n, current)
                    else:
                        if fam_pos:
                            # Türev kelimede eski yorum "eski", "eski (sıfat)", "eski (sf.)", "eski (adj.)" olabilir
                            equiv_tags = ALL_POS_EQUIVALENTS.get(fam_pos, (fam_pos,))
                            tag_match = any(
                                _words_equal_ci(stripped_cur, f"{old_base} ({tg})")
                                for tg in equiv_tags
                            )
                            if not (pattern.fullmatch(stripped_cur) or _words_equal_ci(stripped_cur, old_base) or tag_match):
                                continue
                            if not is_delete:
                                current = _format_comment_with_pos(new_base, fam_pos, pos_lang)
                        elif inc_fam:
                            # Kök kelimenin kendisinde de (isim)/(fiil)/(?) etiketi olabilir
                            m_pos = _POS_TAG_END_RE.search(stripped_cur)
                            cur_base = stripped_cur[: m_pos.start()].strip() if m_pos else stripped_cur
                            if not (pattern.fullmatch(stripped_cur) or _words_equal_ci(cur_base, old_base)):
                                continue
                            if not is_delete:
                                if m_pos and not _POS_TAG_END_RE.search(new_clean):
                                    current = f"{new_base} ({m_pos.group(1)})"
                                else:
                                    current = new_clean
                        else:
                            if not is_delete:
                                current = new_clean
                    matched_any = True
                    if is_delete:
                        should_delete = True
                        break
                    if new_style:
                        desired_style = new_style
                    if new_color:
                        desired_color = new_color
                    if target_norm:
                        matched_word_hint = target_norm
                    elif word:
                        matched_word_hint = word

                if not matched_any:
                    continue
                found += 1

                if should_delete:
                    page.delete_annot(annot)
                    changed += 1
                    page_changed = True
                    continue

                style_changed = bool(desired_style and desired_style != cur_style)
                color_changed = bool(desired_color and not _colors_close(cur_rgb, desired_color))
                text_changed = current != original
                if not style_changed and not color_changed and not text_changed:
                    continue

                if style_changed and desired_style:
                    _recreate_annot_with_style(
                        page,
                        annot,
                        desired_style,
                        current,
                        word_hint=matched_word_hint,
                        new_color=desired_color,
                    )
                else:
                    if text_changed:
                        annot.set_info(content=current)
                    if color_changed and desired_color:
                        annot.set_colors(stroke=desired_color)
                    if color_changed or (annot.type and annot.type[0] == 2):
                        annot.update()
                changed += 1
                page_changed = True
            if page_changed:
                pages_affected.append(page_idx + 1)
            if progress_cb and (loop_i % step_mod == 0 or loop_i == total_pg - 1):
                progress_cb(5 + int(((loop_i + 1) / total_pg) * 85))

        if changed == 0:
            if progress_cb:
                progress_cb(100)
            return ProcessSummary(
                total_matches=found,
                added_count=0,
                skipped_duplicates=0,
                pages_affected=[],
                pending_tmp_path=None,
            )

        if progress_cb:
            progress_cb(94)
        pending_tmp_path = _save_doc_with_defer(doc, output_pdf, defer_if_locked)
        doc = None  # _save_doc_with_defer kapattı
    finally:
        if doc is not None:
            doc.close()

    if progress_cb:
        progress_cb(100)
    return ProcessSummary(
        total_matches=found,
        added_count=changed,
        skipped_duplicates=0,
        pages_affected=pages_affected,
        pending_tmp_path=pending_tmp_path,
    )


def replace_comments_in_pdf(
    input_pdf: str,
    output_pdf: str,
    old_text: str,
    new_text: str,
    partial: bool = False,
    case_sensitive: bool = False,
    defer_if_locked: bool = True,
    word: Optional[str] = None,
) -> ProcessSummary:
    """Tek bir yorum metnini (isteğe bağlı olarak sadece belirli bir kelimede) değiştirir."""
    return replace_comments_batch(
        input_pdf,
        output_pdf,
        [{"old": old_text, "new": new_text, "partial": partial, "word": word}],
        case_sensitive=case_sensitive,
        defer_if_locked=defer_if_locked,
    )


def extract_context_snippet(
    pdf_path: str,
    page_index: int,
    rect: Optional[Tuple[float, float, float, float]],
    word_hint: str = "",
    max_words_each_side: int = 16,
) -> Tuple[str, str, str]:
    """
    Sadece belirtilen TEK sayfadan, belirtilen anotasyon koordinatının (rect)
    etrafındaki cümle bağlamını anlık (~2-5 ms) çıkarır.
    Aynı sayfada aynı kelime birden fazla kez geçse bile her geçişin kendi cümlesini döner.
    Dönüş: (onceki_metin, eslesen_kelime, sonraki_metin)
    """
    doc = _open_pdf(pdf_path)
    try:
        if page_index < 0 or page_index >= len(doc):
            return "", word_hint, ""
        page = doc[page_index]
        raw_words = sorted(page.get_text("words"), key=lambda w: (w[5], w[6], w[7]))
        if not raw_words:
            return "", word_hint, ""

        # Satır sonu kırılmış vurgular için varsa anotasyonun gerçek quad dikdörtgenlerini bul
        match_rects: List[pymupdf.Rect] = []
        if rect and len(rect) == 4:
            target_r = pymupdf.Rect(rect)
            for annot in page.annots() or []:
                if _rects_overlap(annot.rect, target_r, threshold=0.65):
                    verts = annot.vertices
                    if verts and len(verts) >= 4:
                        for i in range(0, len(verts) - 3, 4):
                            match_rects.append(pymupdf.Quad(verts[i : i + 4]).rect)
                    break
            if not match_rects:
                match_rects = [target_r]

        hit_indices: List[int] = []
        if match_rects:
            for idx, w in enumerate(raw_words):
                wr = pymupdf.Rect(w[:4])
                wcy = (wr.y0 + wr.y1) * 0.5
                ww = max(1e-3, wr.x1 - wr.x0)
                for mr in match_rects:
                    if mr.y0 - 2.0 <= wcy <= mr.y1 + 2.0:
                        ov_x = min(wr.x1, mr.x1) - max(wr.x0, mr.x0)
                        if ov_x / ww >= 0.35:
                            hit_indices.append(idx)
                            break

        if not hit_indices and rect and len(rect) == 4:
            # Yedek: rect merkezine en yakın kelime (ör. Sticky Note)
            tx = (rect[0] + rect[2]) * 0.5
            ty = (rect[1] + rect[3]) * 0.5
            best_i = min(
                range(len(raw_words)),
                key=lambda i: (((raw_words[i][0] + raw_words[i][2]) * 0.5 - tx) ** 2)
                + (((raw_words[i][1] + raw_words[i][3]) * 0.5 - ty) ** 2),
            )
            hit_indices = [best_i]

        if not hit_indices:
            return "", word_hint, ""

        start_hit = min(hit_indices)
        end_hit = max(hit_indices)
        hit_block = raw_words[start_hit][5]

        # Geriye doğru cümle başına yürü
        lo = start_hit
        truncated_left = False
        while lo > 0 and (start_hit - lo) < max_words_each_side:
            prev_w = raw_words[lo - 1]
            if prev_w[5] != hit_block:
                break
            txt = prev_w[4]
            if txt.endswith((".", "!", "?")) and len(txt) > 2:
                break
            lo -= 1
        else:
            if lo > 0 and raw_words[lo - 1][5] == hit_block:
                truncated_left = True

        # İleriye doğru cümle sonuna yürü
        hi = end_hit
        truncated_right = False
        while hi + 1 < len(raw_words) and (hi - end_hit) < max_words_each_side:
            cur_txt = raw_words[hi][4]
            if hi > end_hit and cur_txt.endswith((".", "!", "?")) and len(cur_txt) > 2:
                break
            nxt_w = raw_words[hi + 1]
            if nxt_w[5] != raw_words[end_hit][5]:
                break
            hi += 1
        else:
            if hi + 1 < len(raw_words) and raw_words[hi + 1][5] == raw_words[end_hit][5]:
                if not raw_words[hi][4].endswith((".", "!", "?")):
                    truncated_right = True

        def _join_tokens(tokens: List[str]) -> str:
            merged: List[str] = []
            for t in tokens:
                if merged and len(merged[-1]) >= 2 and merged[-1].endswith(_HYPHEN_CHARS):
                    merged[-1] = merged[-1][:-1] + t
                else:
                    merged.append(t)
            return " ".join(merged)

        before = _join_tokens([raw_words[i][4] for i in range(lo, start_hit)])
        hit_str = _join_tokens([raw_words[i][4] for i in range(start_hit, end_hit + 1)])
        after = _join_tokens([raw_words[i][4] for i in range(end_hit + 1, hi + 1)])
        if truncated_left and before:
            before = "..." + before
        if truncated_right and after:
            after = after + "..."
        return before, hit_str, after
    finally:
        doc.close()


def apply_batch_comments_to_pdf(
    input_pdf: str,
    output_pdf: str,
    entries: List[dict],
    default_style: str = ANNOT_TYPE_HIGHLIGHT,
    default_color_rgb: Tuple[float, float, float] = COMMENT_COLORS["Sarı"],
    author: str = "",
    case_sensitive: bool = False,
    whole_word: bool = True,
    prefix_match: bool = True,
    include_word_family: bool = False,
    word_family_lang: str = "en",
    pos_tag_lang: str = "tr",
    page_range: str = "",
    use_entry_styles: bool = True,
    skip_duplicates: bool = True,
    defer_if_locked: bool = True,
    progress_cb: Optional[Callable[[int], None]] = None,
) -> ProcessSummary:
    """
    Birden fazla (kelime, yorum) çiftini PDF'i TEK seferde açıp her sayfayı TEK seferde
    tarayarak hızlıca uygular ve tek seferde kaydeder.
    Her entry: {"word": str, "comment": str, "style": Optional[str], "color_key": Optional[str]}
    """
    if not entries:
        return ProcessSummary(0, 0, 0, [], None, words_matched=0, total_words=0)
    if os.path.exists(output_pdf) and not os.access(output_pdf, os.W_OK):
        raise PdfReadOnlyError(
            "PDF dosyası 'Salt okunur'. Dosyaya sağ tıklayıp Özellikler'den "
            "'Salt okunur' işaretini kaldırın."
        )

    doc = _open_pdf(input_pdf)
    num_pages = len(doc)
    try:
        target_pages = parse_page_range(page_range, num_pages)
    except Exception:
        doc.close()
        raise
    scan_pages = target_pages if target_pages is not None else list(range(num_pages))
    if not scan_pages:
        doc.close()
        if progress_cb:
            progress_cb(100)
        return ProcessSummary(0, 0, 0, [], None, words_matched=0, total_words=len(entries))

    prepared = []
    for e in entries:
        w = (e.get("word") or "").strip()
        c = (e.get("comment") or "").strip()
        if not w or not c:
            continue
        e_style = (e.get("style") or default_style) if use_entry_styles else default_style
        e_ckey = e.get("color_key") if use_entry_styles else None
        e_rgb = COMMENT_COLORS.get(e_ckey, default_color_rgb) if e_ckey else default_color_rgb
        fam_map = get_word_family(w, word_family_lang) if include_word_family else {}
        prepared.append((w, c, e_style, e_rgb, fam_map))

    if not prepared:
        doc.close()
        return ProcessSummary(0, 0, 0, [], None, words_matched=0, total_words=0)

    total_matches = 0
    added_count = 0
    skipped_duplicates = 0
    pages_affected: List[int] = []
    matched_word_indices: set[int] = set()
    pending_tmp_path: Optional[str] = None

    try:
        pdf_sig = _get_pdf_sig(input_pdf)
        total_steps = max(1, len(scan_pages))
        step_mod = max(1, total_steps // 25)
        if progress_cb:
            progress_cb(5)

        for pos, page_idx in enumerate(scan_pages):
            page = doc[page_idx]
            page_added = False
            for w_idx, (word, comment_text, annot_style, color_rgb, fam_map) in enumerate(prepared):
                matches = _find_matches_on_page(
                    page,
                    word,
                    case_sensitive=case_sensitive,
                    whole_word=whole_word,
                    prefix_match=prefix_match,
                    pdf_sig=pdf_sig,
                )
                fam_matches = (
                    _find_family_matches_on_page(
                        page, fam_map, matches, word, word_family_lang, pdf_sig=pdf_sig
                    )
                    if include_word_family
                    else []
                )
                if not matches and not fam_matches:
                    continue
                matched_word_indices.add(w_idx)
                if include_word_family:
                    page_items: List[Tuple[List[pymupdf.Rect], str]] = [
                        (
                            rects,
                            _format_comment_with_pos(
                                comment_text,
                                _pos_for_rects(page, rects, word, word_family_lang),
                                pos_tag_lang,
                            ),
                        )
                        for rects in matches
                    ]
                    for rects, pos_label, _form in fam_matches:
                        page_items.append(
                            (rects, _format_comment_with_pos(comment_text, pos_label, pos_tag_lang))
                        )
                else:
                    page_items = [(rects, comment_text) for rects in matches]

                for rects, item_comment in page_items:
                    total_matches += 1
                    if skip_duplicates and _has_duplicate_comment(page, rects, item_comment):
                        skipped_duplicates += 1
                        continue
                    if annot_style == ANNOT_TYPE_UNDERLINE:
                        annot = page.add_underline_annot(rects)
                    elif annot_style == ANNOT_TYPE_STICKY_NOTE:
                        anchor = pymupdf.Point(rects[-1].x1 + 2, rects[-1].y0)
                        annot = page.add_text_annot(anchor, item_comment, icon="Comment")
                    else:
                        annot = page.add_highlight_annot(rects)
                    annot.set_info(content=item_comment, title=author, subject=word)
                    annot.set_colors(stroke=color_rgb)
                    annot.update()
                    added_count += 1
                    page_added = True

            if page_added:
                pages_affected.append(page_idx + 1)
            if progress_cb and (pos % step_mod == 0 or pos == total_steps - 1):
                progress_cb(5 + int(((pos + 1) / total_steps) * 85))

        if added_count == 0:
            if progress_cb:
                progress_cb(100)
            return ProcessSummary(
                total_matches=total_matches,
                added_count=0,
                skipped_duplicates=skipped_duplicates,
                pages_affected=[],
                pending_tmp_path=None,
                words_matched=len(matched_word_indices),
                total_words=len(prepared),
            )

        if progress_cb:
            progress_cb(94)
        pending_tmp_path = _save_doc_with_defer(doc, output_pdf, defer_if_locked)
        doc = None
    finally:
        if doc is not None:
            doc.close()

    if progress_cb:
        progress_cb(100)
    return ProcessSummary(
        total_matches=total_matches,
        added_count=added_count,
        skipped_duplicates=skipped_duplicates,
        pages_affected=pages_affected,
        pending_tmp_path=pending_tmp_path,
        words_matched=len(matched_word_indices),
        total_words=len(prepared),
    )
