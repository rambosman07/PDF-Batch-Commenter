"""
Çevrimdışı çok dilli kelime ailesi (WordNet / Open Multilingual Wordnet) modülü.
- İngilizce ('en') uygulama içinde gömülü olarak hazır gelir.
- Diğer diller (Fransızca, Japonca, İspanyolca, İtalyanca, Arapça, Çince vb.)
  tek tıkla Open Multilingual Wordnet (OMW 1.4) üzerinden otomatik indirilip
  %APPDATA%\\PdfTopluYorum\\dicts\\ klasörüne kaydedilir.
"""

from __future__ import annotations

import gzip
import io
import json
import os
import sys
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

OMW_ZIP_URL = "https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/corpora/omw-1.4.zip"

# (dil_kodu, görünen_ad, omw_zip_ici_yol)
SUPPORTED_LANGUAGES: List[Tuple[str, str, Optional[str]]] = [
    ("en", "İngilizce", None),
    ("fra", "Fransızca", "omw-1.4/fra/wn-data-fra.tab"),
    ("jpn", "Japonca", "omw-1.4/jpn/wn-data-jpn.tab"),
    ("spa", "İspanyolca", "omw-1.4/spa/wn-data-spa.tab"),
    ("ita", "İtalyanca", "omw-1.4/ita/wn-data-ita.tab"),
    ("por", "Portekizce", "omw-1.4/por/wn-data-por.tab"),
    ("arb", "Arapça", "omw-1.4/arb/wn-data-arb.tab"),
    ("cmn", "Çince", "omw-1.4/cmn/wn-data-cmn.tab"),
    ("nld", "Felemenkçe", "omw-1.4/nld/wn-data-nld.tab"),
    ("pol", "Lehçe", "omw-1.4/pol/wn-data-pol.tab"),
    ("swe", "İsveççe", "omw-1.4/swe/wn-data-swe.tab"),
    ("fin", "Fince", "omw-1.4/fin/wn-data-fin.tab"),
    ("ell", "Yunanca", "omw-1.4/ell/wn-data-ell.tab"),
]

_LANG_BY_CODE = {code: (name, member) for code, name, member in SUPPORTED_LANGUAGES}

_POS_LABELS = {
    "n": "n.",
    "v": "v.",
    "a": "adj.",
    "adj": "adj.",
    "s": "adj.",
    "r": "adv.",
    "adv": "adv.",
}

_DB_CACHE: Dict[str, Dict[str, List[List[str]]]] = {}


def _bundled_path(filename: str) -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, filename)


def dicts_dir() -> Path:
    override = os.environ.get("PDF_TOPLU_YORUM_DICTS")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "PdfTopluYorum" / "dicts"


def _lang_file_path(lang_code: str) -> str:
    if lang_code == "en":
        return _bundled_path("word_families.json.gz")
    return str(dicts_dir() / f"{lang_code}.json.gz")


def is_language_installed(lang_code: str) -> bool:
    return os.path.isfile(_lang_file_path(lang_code))


def _load_db(lang_code: str) -> Dict[str, List[List[str]]]:
    if lang_code in _DB_CACHE:
        return _DB_CACHE[lang_code]
    path = _lang_file_path(lang_code)
    if not os.path.isfile(path):
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    _DB_CACHE[lang_code] = data
    return data


def _load_synset_links() -> Dict[str, List[str]]:
    path = _bundled_path("synset_links.json.gz")
    if not os.path.isfile(path):
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def build_language_from_tab(tab_text: str, lang_code: str) -> Dict[str, List[List[str]]]:
    """OMW .tab içeriğini gömülü synset_links ile birleştirip kelime ailesi sözlüğü üretir."""
    synset_links = _load_synset_links()
    synset_words: Dict[str, Set[str]] = defaultdict(set)
    word_synsets: Dict[str, Set[str]] = defaultdict(set)

    for line in tab_text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        syn_id, rel, lemma = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if not rel.endswith("lemma"):
            continue
        w = lemma.lower()
        if " " in w or "_" in w or len(w) < 2:
            continue
        # OMW synset ID: 00001740-a
        if len(syn_id) >= 10 and syn_id[-2] == "-":
            pos = syn_id[-1]
            if pos == "s":
                syn_id = syn_id[:-1] + "a"
            synset_words[syn_id].add(w)
            word_synsets[w].add(syn_id)

    pos_norm = {"n": "n", "v": "v", "a": "adj", "r": "adv"}
    priority = ("adj", "adv", "v", "n")
    families: Dict[str, List[List[str]]] = {}

    for w, syns in word_synsets.items():
        members: Dict[str, Set[str]] = defaultdict(set)
        for s in syns:
            for linked in synset_links.get(s, ()):
                rpos = pos_norm.get(linked[-1])
                if not rpos:
                    continue
                for rw in synset_words.get(linked, ()):
                    if rw != w:
                        members[rw].add(rpos)
        if members:
            compact = []
            for mw, poses in sorted(members.items()):
                chosen = next((p for p in priority if p in poses), sorted(poses)[0])
                compact.append([mw, chosen])
            families[w] = compact

    out_dir = dicts_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{lang_code}.json.gz"
    tmp_path = out_dir / f".{lang_code}.json.gz.tmp"
    with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(families, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp_path, out_path)
    _DB_CACHE[lang_code] = families
    return families


def download_language_dict(
    lang_code: str,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> int:
    """
    Seçilen dilin sözlüğünü Open Multilingual Wordnet (OMW 1.4) üzerinden indirir,
    yerel sözlüğe dönüştürür ve kaç kelime eklendiğini döner.
    """
    if lang_code == "en":
        return len(_load_db("en"))
    if lang_code not in _LANG_BY_CODE:
        raise ValueError(f"Desteklenmeyen dil kodu: {lang_code}")

    lang_name, zip_member = _LANG_BY_CODE[lang_code]
    if not zip_member:
        return len(_load_db(lang_code))

    if progress_cb:
        progress_cb(f"{lang_name} sözlüğü indiriliyor...")

    req = urllib.request.Request(OMW_ZIP_URL, headers={"User-Agent": "PDFTopluYorum/1.0"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        raw_zip = resp.read()

    if progress_cb:
        progress_cb(f"{lang_name} sözlüğü hazırlanıyor...")

    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        # Bazı sürümlerde yol prefix'i değişebilir; son ekle eşleştir
        target_member = None
        for name in zf.namelist():
            if name.endswith(f"wn-data-{lang_code}.tab"):
                target_member = name
                break
        if not target_member:
            raise RuntimeError(f"İndirilen pakette {lang_name} ({lang_code}) dosyası bulunamadı.")
        tab_text = zf.read(target_member).decode("utf-8", errors="replace")

    families = build_language_from_tab(tab_text, lang_code)
    return len(families)


def _inflect_en(word: str, pos: str) -> Set[str]:
    """İngilizce türev kelimenin yaygın çekim hallerini üretir."""
    forms = {word}
    if len(word) < 3 or not word.isascii():
        return forms

    if pos == "n":
        if word.endswith(("s", "x", "z", "ch", "sh")):
            forms.add(word + "es")
        elif word.endswith("y") and len(word) > 3 and word[-2] not in "aeiou":
            forms.add(word[:-1] + "ies")
        else:
            forms.add(word + "s")
    elif pos == "v":
        if word.endswith("e") and not word.endswith(("ee", "ye", "oe")):
            forms.add(word + "s")
            forms.add(word + "d")
            forms.add(word[:-1] + "ing")
        elif word.endswith("y") and len(word) > 3 and word[-2] not in "aeiou":
            forms.add(word[:-1] + "ies")
            forms.add(word[:-1] + "ied")
            forms.add(word + "ing")
        elif word.endswith(("s", "x", "z", "ch", "sh", "o")):
            forms.add(word + "es")
            forms.add(word + "ed")
            forms.add(word + "ing")
        else:
            forms.add(word + "s")
            forms.add(word + "ed")
            forms.add(word + "ing")
    elif pos == "adj":
        if word.endswith("e"):
            forms.add(word + "r")
            forms.add(word + "st")
        elif word.endswith("y") and len(word) > 3 and word[-2] not in "aeiou":
            forms.add(word[:-1] + "ier")
            forms.add(word[:-1] + "iest")
    return forms


def get_word_family(search_term: str, lang_code: str = "en") -> Dict[str, str]:
    """
    Seçilen dildeki kelime ailesi türevlerini ve tür etiketlerini döner.
    Dönüş: {türev_kelime_küçük: "adj." | "v." | "n." | "adv."}
    """
    term = search_term.strip().lower()
    if not term or " " in term:
        return {}

    db = _load_db(lang_code)
    if not db:
        return {}

    entries = db.get(term)
    if not entries and lang_code == "en":
        for suffix in ("ies", "es", "s", "ed", "ing"):
            if term.endswith(suffix) and len(term) - len(suffix) >= 3:
                stem = term[: -len(suffix)] + ("y" if suffix == "ies" else "")
                if stem in db:
                    entries = db[stem]
                    break
                if (stem + "e") in db:
                    entries = db[stem + "e"]
                    break
    if not entries:
        return {}

    result: Dict[str, str] = {}
    for member, pos in entries:
        if member == term:
            continue
        label = _POS_LABELS.get(pos, f"{pos}.")
        forms = _inflect_en(member, pos) if lang_code == "en" else {member}
        for form in forms:
            if form != term and form not in result:
                result[form] = label
    return result
