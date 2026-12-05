"""
PDF Toplu Yorum Motoru (Adobe Acrobat uyumlu yerli PDF anotasyonları üretir).
"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pymupdf

from word_families import get_word_family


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
            "Bu PDF parola ile korunuyor. Önce parolayı kaldırıp (Acrobat: Dosya > Özellikler > "
            "Güvenlik) tekrar deneyin."
        )
    return doc


_APOSTROPHES = ("'", "\u2019", "\u2018", "`")

# 'Ekli/çoğul hallerini de dahil et' seçeneğinde, aranan kelimenin sonuna gelebilecek en fazla harf sayısı
MAX_SUFFIX_LEN = 6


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


def _extract_annot_target_text(page: pymupdf.Page, annot: pymupdf.Annot) -> str:
    """Bir anotasyonun (özellikle vurgu/altı çizili) altındaki metni çıkarır."""
    annot_type_code = annot.type[0]
    # 8: Highlight, 9: Underline, 10: Squiggly, 11: StrikeOut
    if annot_type_code in (8, 9, 10, 11):
        vertices = annot.vertices
        if vertices and len(vertices) >= 4:
            parts: List[str] = []
            for i in range(0, len(vertices) - 3, 4):
                quad = pymupdf.Quad(vertices[i : i + 4])
                piece = page.get_text("text", clip=quad.rect).strip()
                if piece:
                    parts.append(piece)
            if parts:
                return " ".join(parts).strip()
        return page.get_text("text", clip=annot.rect).strip()

    # 0: Text (Sticky Note) — ikonun hemen yanındaki metni tahmin etmeye çalış
    if annot_type_code == 0:
        expanded = pymupdf.Rect(
            annot.rect.x0 - 40,
            annot.rect.y0 - 6,
            annot.rect.x1 + 40,
            annot.rect.y1 + 6,
        )
        text = page.get_text("text", clip=expanded).strip()
        # İlk anlamlı kelimeyi al
        if text:
            first_line = text.splitlines()[0].strip()
            return first_line[:60]
    return ""


def scan_existing_comments(pdf_path: str) -> List[ExistingComment]:
    """PDF dosyasındaki tüm mevcut yorumları (içeriği olan anotasyonları) tarar."""
    results: List[ExistingComment] = []
    doc = pymupdf.open(pdf_path)
    try:
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            annots = page.annots()
            if not annots:
                continue
            for annot in annots:
                info = annot.info or {}
                content = (info.get("content") or "").strip()
                if not content:
                    continue
                author = (info.get("title") or "").strip()
                word_text = _extract_annot_target_text(page, annot)
                type_name = annot.type[1] if annot.type else "Highlight"
                colors = annot.colors or {}
                stroke = colors.get("stroke")
                rgb: Optional[Tuple[float, float, float]] = None
                if stroke and len(stroke) == 3:
                    rgb = (float(stroke[0]), float(stroke[1]), float(stroke[2]))

                results.append(
                    ExistingComment(
                        page_index=page_idx,
                        page_number=page_idx + 1,
                        word_text=word_text,
                        comment_text=content,
                        author=author,
                        annot_type=type_name,
                        color=rgb,
                    )
                )
    finally:
        doc.close()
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


def _find_matches_on_page(
    page: pymupdf.Page,
    search_term: str,
    case_sensitive: bool = False,
    whole_word: bool = True,
    prefix_match: bool = False,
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

        logical_words = _build_logical_words(page.get_text("words"))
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
        logical_words = _build_logical_words(page.get_text("words"))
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
) -> List[Tuple[List[pymupdf.Rect], str, str]]:
    """
    Sayfada kelime ailesi türevlerini arar.
    Dönüş: [(rects, pos_label, eslesen_kelime_kucuk), ...]
    """
    if not family_map:
        return []

    existing_rects = [r for grp in existing_matches for r in grp]
    logical_words = _build_logical_words(page.get_text("words"))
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
                key = _nfc(_strip_punct(p) or p).lower()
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
    Paralel işlem işçisi: belirtilen sayfa aralığını salt-okunur tarar ve
    sadece saf (picklable) koordinat demetlerini döner.
    Dönüş: [(page_idx, [(x0,y0,x1,y1), ...], pos_label_or_None, form_or_None), ...]
    """
    (
        pdf_path,
        start_page,
        end_page,
        search_term,
        case_sensitive,
        whole_word,
        prefix_match,
        family_map,
    ) = args
    doc = pymupdf.open(pdf_path)
    out: List[Tuple[int, List[Tuple[float, float, float, float]], Optional[str], Optional[str]]] = []
    try:
        for page_idx in range(start_page, end_page):
            page = doc[page_idx]
            matches = _find_matches_on_page(
                page,
                search_term,
                case_sensitive=case_sensitive,
                whole_word=whole_word,
                prefix_match=prefix_match,
            )
            for rects in matches:
                out.append((page_idx, [(r.x0, r.y0, r.x1, r.y1) for r in rects], None, None))
            if family_map:
                fam_matches = _find_family_matches_on_page(page, family_map, matches)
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
) -> Dict[int, List[Tuple[List[pymupdf.Rect], Optional[str], Optional[str]]]]:
    """
    Sayfa sayısına göre PDF'i dinamik olarak 2/4/6 parçaya bölüp paralel tarar.
    Dönüş: {page_idx: [(rects, pos_label_or_None, form_or_None), ...]}
    """
    n_workers = workers if workers is not None else choose_worker_count(num_pages)
    n_workers = max(1, min(n_workers, num_pages))
    chunk = (num_pages + n_workers - 1) // n_workers
    tasks = []
    for start in range(0, num_pages, chunk):
        end = min(start + chunk, num_pages)
        tasks.append(
            (
                pdf_path,
                start,
                end,
                search_term,
                case_sensitive,
                whole_word,
                prefix_match,
                family_map,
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
) -> Tuple[int, List[Tuple[int, int]], Dict[str, Tuple[str, int]]]:
    """
    PDF üzerinde eşleşmeleri ve varsa bulunan kelime ailesi türevlerini önizler.
    Büyük PDF'lerde (>=120 sayfa) otomatik paralel tarama kullanır.
    Dönüş: (toplam, [(sayfa, adet)], {turev_kelime: (pos_etiketi, adet)})
    """
    doc = _open_pdf(pdf_path)
    num_pages = len(doc)
    family_map = get_word_family(search_term, word_family_lang) if include_word_family else {}
    total = 0
    per_page: List[Tuple[int, int]] = []
    family_hits: Dict[str, Tuple[str, int]] = {}

    if choose_worker_count(num_pages) > 1:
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
            )
            for page_idx in sorted(by_page):
                items = by_page[page_idx]
                for _rects, pos_label, form in items:
                    if pos_label and form:
                        prev = family_hits.get(form)
                        family_hits[form] = (pos_label, (prev[1] if prev else 0) + 1)
                total += len(items)
                per_page.append((page_idx + 1, len(items)))
            return total, per_page, family_hits
        except Exception:
            # Paralel süreç başlatılamazsa tek işlemle güvenle devam et
            doc = _open_pdf(pdf_path)

    try:
        for page_idx in range(num_pages):
            page = doc[page_idx]
            matches = _find_matches_on_page(
                page,
                search_term,
                case_sensitive=case_sensitive,
                whole_word=whole_word,
                prefix_match=prefix_match,
            )
            fam_matches = (
                _find_family_matches_on_page(page, family_map, matches)
                if family_map
                else []
            )
            for _rects, pos_label, form in fam_matches:
                prev = family_hits.get(form)
                family_hits[form] = (pos_label, (prev[1] if prev else 0) + 1)

            count = len(matches) + len(fam_matches)
            if count:
                total += count
                per_page.append((page_idx + 1, count))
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
) -> ProcessSummary:
    """
    Aranan kelime/ifadenin geçtiği her yere Adobe Acrobat / ONLYOFFICE uyumlu PDF yorumu ekler.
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
    family_map = get_word_family(search_term, word_family_lang) if include_word_family else {}
    total_matches = 0
    added_count = 0
    skipped_duplicates = 0
    pages_affected: List[int] = []
    pending_tmp_path: Optional[str] = None

    # Büyük PDF'lerde (>=120 sayfa) koordinatları paralel tara, sonra tek seferde yaz
    parallel_hits: Optional[Dict[int, List[Tuple[List[pymupdf.Rect], Optional[str], Optional[str]]]]] = None
    if choose_worker_count(num_pages) > 1:
        try:
            parallel_hits = _collect_matches_parallel(
                input_pdf,
                num_pages,
                search_term,
                case_sensitive,
                whole_word,
                prefix_match,
                family_map,
            )
        except Exception:
            parallel_hits = None

    try:
        page_indices = sorted(parallel_hits) if parallel_hits is not None else range(num_pages)
        for page_idx in page_indices:
            page = doc[page_idx]
            if parallel_hits is not None:
                page_items: List[Tuple[List[pymupdf.Rect], str]] = [
                    (rects, f"{comment_text} ({pos_label})" if pos_label else comment_text)
                    for rects, pos_label, _form in parallel_hits[page_idx]
                ]
            else:
                matches = _find_matches_on_page(
                    page,
                    search_term,
                    case_sensitive=case_sensitive,
                    whole_word=whole_word,
                    prefix_match=prefix_match,
                )
                fam_matches = (
                    _find_family_matches_on_page(page, family_map, matches)
                    if family_map
                    else []
                )
                if not matches and not fam_matches:
                    continue
                page_items = [(rects, comment_text) for rects in matches]
                for rects, pos_label, _form in fam_matches:
                    page_items.append((rects, f"{comment_text} ({pos_label})"))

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

                annot.set_info(content=item_comment, title=author)
                annot.set_colors(stroke=color_rgb)
                annot.update()

                added_count += 1
                page_added = True

            if page_added:
                pages_affected.append(page_idx + 1)

        # Hiç yeni yorum eklenmediyse dosyaya dokunma (gereksiz yeniden yazma ve kayıp riski yok)
        if added_count == 0:
            return ProcessSummary(
                total_matches=total_matches,
                added_count=0,
                skipped_duplicates=skipped_duplicates,
                pages_affected=[],
                pending_tmp_path=None,
            )

        # Kaydet: geçici dosyaya yaz, sonra hedef dosyanın üzerine koy
        target_dir = str(Path(output_pdf).parent)
        fd, tmp_path = tempfile.mkstemp(suffix=".pdf", prefix=".tmp_yorum_", dir=target_dir)
        os.close(fd)
        try:
            doc.save(tmp_path, garbage=3, deflate=True)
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
        doc.save(tmp_path, garbage=3, deflate=True)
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

    new_annot.set_info(content=new_content, title=author)
    new_annot.set_colors(stroke=color_rgb)
    new_annot.update()
    page.delete_annot(annot)


def replace_comments_batch(
    input_pdf: str,
    output_pdf: str,
    items: List[dict],
    case_sensitive: bool = False,
    defer_if_locked: bool = True,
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
        prepared.append(
            (
                re.compile(re.escape(_nfc(old_clean)), flags),
                new_clean,
                bool(it.get("partial", False)),
                _norm_target(it["word"]) if it.get("word") else None,
                old_style,
                new_style,
                new_color,
                is_delete,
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
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            annots = list(page.annots() or [])
            if not annots:
                continue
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

                for pattern, new_clean, partial, word, old_style, new_style, new_color, is_delete in prepared:
                    if old_style is not None and cur_style != old_style:
                        continue
                    if word is not None:
                        if target_norm is None:
                            target_norm = _norm_target(_extract_annot_target_text(page, annot))
                        if not _words_equal_ci(target_norm, word):
                            continue
                    if partial:
                        if not pattern.search(current):
                            continue
                        if not is_delete:
                            current = pattern.sub(lambda _m, n=new_clean: n, current)
                    else:
                        if pattern.fullmatch(current.strip()) is None:
                            continue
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
                    if word:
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

        if changed == 0:
            return ProcessSummary(
                total_matches=found,
                added_count=0,
                skipped_duplicates=0,
                pages_affected=[],
                pending_tmp_path=None,
            )

        pending_tmp_path = _save_doc_with_defer(doc, output_pdf, defer_if_locked)
        doc = None  # _save_doc_with_defer kapattı
    finally:
        if doc is not None:
            doc.close()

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
