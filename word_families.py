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
    ("tr", "Türkçe", None),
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
_POS_INDEX_CACHE: Dict[str, Dict[str, str]] = {}

_EN_CLOSED_POS: Dict[str, str] = {
    # Prepositions
    **{
        w: "prep."
        for w in (
            "about", "above", "across", "after", "against", "along", "amid", "amidst",
            "among", "amongst", "around", "before", "behind", "below", "beneath",
            "beside", "besides", "between", "beyond", "concerning", "despite", "during",
            "except", "from", "inside", "into", "near", "onto", "opposite", "outside",
            "over", "regarding", "since", "through", "throughout", "toward", "towards",
            "under", "underneath", "until", "unto", "upon", "with", "within", "without",
        )
    },
    # Conjunctions
    **{
        w: "conj."
        for w in (
            "although", "and", "because", "but", "either", "neither", "nor",
            "provided", "though", "unless", "whereas", "whether", "while", "whilst",
        )
    },
    # Pronouns
    **{
        w: "pron."
        for w in (
            "he", "her", "hers", "herself", "him", "himself", "his", "it", "its",
            "itself", "me", "mine", "myself", "ours", "ourselves", "she", "their",
            "theirs", "them", "themselves", "these", "they", "this", "those", "us",
            "we", "what", "whatever", "which", "whichever", "who", "whoever", "whom",
            "whose", "you", "your", "yours", "yourself", "yourselves",
        )
    },
    # Common adverbs not always linked derivationally in WordNet
    **{
        w: "adv."
        for w in (
            "almost", "already", "also", "always", "again", "anyway", "anywhere",
            "elsewhere", "enough", "even", "ever", "everywhere", "furthermore",
            "hence", "here", "however", "indeed", "instead", "later", "maybe",
            "meanwhile", "moreover", "never", "nevertheless", "nonetheless", "now",
            "nowhere", "often", "once", "otherwise", "perhaps", "quite", "rather",
            "seldom", "sometimes", "somewhere", "soon", "still", "then", "there",
            "therefore", "thus", "today", "together", "tomorrow", "too", "twice",
            "very", "yesterday", "yet",
        )
    },
}

_TR_CLOSED_POS: Dict[str, str] = {
    **{
        w: "prep."
        for w in (
            "için", "gibi", "kadar", "göre", "karşı", "doğru", "rağmen", "karşın",
            "dolayı", "ötürü", "beri", "itibaren", "başka", "dair", "üzere", "değin",
        )
    },
    **{
        w: "conj."
        for w in (
            "ancak", "fakat", "lakin", "ama", "çünkü", "veya", "yahut", "veyahut",
            "oysa", "oysaki", "halbuki", "madem", "mademki", "meğer", "üstelik",
            "ayrıca", "hatta", "yani", "demek", "dolayısıyla", "nitekim", "böylece",
        )
    },
    **{
        w: "pron."
        for w in (
            "ben", "sen", "biz", "siz", "onlar", "kendi", "kendisi", "biri", "birisi",
            "herkes", "kimse", "hiçbiri", "bazısı", "hepsi", "tümü", "diğeri", "öteki",
        )
    },
}

_EN_NOUN_SUFFIXES = (
    "tions", "sions", "ments", "ities", "ances", "ences", "ships", "hoods",
    "tion", "sion", "ment", "ness", "ity", "ance", "ence", "ism", "ist", "ship", "hood",
)
_EN_ADJ_SUFFIXES = ("able", "ible", "ous", "ful", "less", "ive", "ical", "ary", "ory")
_EN_VERB_SUFFIXES = ("izes", "ized", "izing", "ises", "ised", "ising", "ifies", "ified", "ifying", "ize", "ise", "ify")
_EN_LY_NOT_ADV = {
    "only", "early", "daily", "weekly", "monthly", "yearly", "likely", "unlikely",
    "friendly", "lonely", "lovely", "ugly", "silly", "holy", "lively", "deadly",
    "costly", "elderly", "timely", "orderly", "belly", "bully", "chilly", "curly",
    "family", "fly", "italy", "jelly", "jolly", "lily", "rally", "reply", "supply",
    "apply", "imply", "multiply", "comply", "rely", "ally", "assembly", "anomaly",
}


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
    if lang_code == "tr":
        return True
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
    _POS_INDEX_CACHE.pop(lang_code, None)
    _WORD_POS_CACHE.clear()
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


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


# Türkçe yapım ekleri: uzun ekler önce kontrol edilir (daha spesifik -> genel)
_TR_DERIV_RULES: List[Tuple[Tuple[str, ...], str]] = [
    # Zarf yapım ekleri -> adv.
    (
        (
            "casına", "cesine", "çasına", "çesine",
            "lıkla", "likle", "lukla", "lükle",
            "lıca", "lice", "luca", "lüce",
            "sızca", "sizce", "suzca", "süzce",
            "ca", "ce", "ça", "çe",
        ),
        "adv.",
    ),
    # İsim yapım ekleri -> n.
    (
        (
            "sızlık", "sizlik", "suzluk", "süzlük",
            "lılık", "lilik", "luluk", "lülük",
            "sallık", "sellik",
            "lık", "lik", "luk", "lük",
            "cılık", "cilik", "culuk", "cülük",
            "çılık", "çilik", "çuluk", "çülük",
            "cı", "ci", "cu", "cü",
            "çı", "çi", "çu", "çü",
            "daş", "deş", "taş", "teş",
            "izm", "ist",
        ),
        "n.",
    ),
    # Sıfat yapım ekleri -> adj.
    (
        (
            "sal", "sel",
            "sız", "siz", "suz", "süz",
            "lı", "li", "lu", "lü",
            "msı", "msi", "msu", "msü",
            "ımsı", "imsi", "umsu", "ümsü",
            "cıl", "cil", "cul", "cül",
            "çıl", "çil", "çul", "çül",
            "ıcı", "ici", "ucu", "ücü",
            "yıcı", "yici", "yucu", "yücü",
            "k",  # ekonomi -> ekonomik (aşağıda özel kural ile kontrollü)
        ),
        "adj.",
    ),
    # Fiil yapım ekleri -> v.
    (
        (
            "lan", "len", "laş", "leş",
            "lat", "let", "la", "le",
            "mak", "mek",
        ),
        "v.",
    ),
]

_TR_VERB_INFL = (
    "mak", "mek", "ıyor", "iyor", "uyor", "üyor", "yor",
    "dı", "di", "du", "dü", "tı", "ti", "tu", "tü",
    "mış", "miş", "muş", "müş",
    "acak", "ecek", "yacak", "yecek",
    "ır", "ir", "ur", "ür", "ar", "er", "r",
    "an", "en", "yan", "yen",
    "arak", "erek", "ıp", "ip", "up", "üp",
    "ma", "me", "ması", "mesi", "makla", "mekle",
)

_TR_NOUN_INFL = (
    "", "lar", "ler", "ların", "lerin", "ları", "leri",
    "da", "de", "ta", "te", "dan", "den", "tan", "ten",
    "ı", "i", "u", "ü", "yı", "yi", "yu", "yü",
    "a", "e", "ya", "ye", "ın", "in", "un", "ün",
    "la", "le", "yla", "yle", "dır", "dir", "dur", "dür",
    "tır", "tir", "tur", "tür",
)


def _tr_stem_variants(stem: str) -> List[str]:
    """Kök için ünsüz yumuşaması varyantlarını döner (kitap -> kitab, mantık -> mantığ)."""
    variants = [stem]
    if stem.endswith("p"):
        variants.append(stem[:-1] + "b")
    elif stem.endswith("ç"):
        variants.append(stem[:-1] + "c")
    elif stem.endswith("t"):
        variants.append(stem[:-1] + "d")
    elif stem.endswith("k"):
        variants.append(stem[:-1] + "ğ")
    return variants


def match_turkish_derivative(search_term: str, candidate: str) -> Optional[str]:
    """
    Türkçe morfoloji kurallarıyla candidate kelimesinin search_term'in türevi olup
    olmadığını kontrol eder. Türevse tür etiketini ('adj.', 'n.', 'adv.', 'v.'),
    değilse None döner.
    """
    base = _tr_lower(search_term.strip())
    cand = _tr_lower(candidate.strip())
    if not base or not cand or " " in base or len(base) < 3 or cand == base:
        return None

    # Mastar (-mak/-mek) ile arandıysa kökü çıkar
    stems = [base]
    if base.endswith(("mak", "mek")) and len(base) >= 5:
        stems.append(base[:-3])

    all_stems: List[str] = []
    for st in stems:
        for v in _tr_stem_variants(st):
            if v not in all_stems:
                all_stems.append(v)

    for stem in all_stems:
        if not cand.startswith(stem) or len(cand) <= len(stem):
            continue
        rem = cand[len(stem) :]
        for suffixes, pos_label in _TR_DERIV_RULES:
            for suf in suffixes:
                if suf == "k":
                    # Sadece ünlüyle biten yabancı kökenli kelimelerde -k -> adj. (ekonomi -> ekonomik)
                    if stem[-1] not in "iıuüoöae":
                        continue
                if not rem.startswith(suf):
                    continue
                tail = rem[len(suf) :]
                if pos_label == "v.":
                    # Fiil yapım eki + fiil çekimi (ör. hız + lan + dı, güzel + leş + iyor)
                    if tail == "" or any(tail.startswith(vi) for vi in _TR_VERB_INFL):
                        return pos_label
                else:
                    # İsim/sıfat/zarf yapım eki + kısa çekim eki (ör. bilimsel + dir, güzellik + leri)
                    if tail in _TR_NOUN_INFL or (len(tail) <= 4 and tail.isalpha() and suf != "k"):
                        return pos_label
    return None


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


def _load_pos_index(lang_code: str) -> Dict[str, str]:
    """Yüklü sözlükten her kelimenin temel türünü (adj./v./n./adv.) O(1) aramalık indeksler."""
    if lang_code in _POS_INDEX_CACHE:
        return _POS_INDEX_CACHE[lang_code]
    db = _load_db(lang_code)
    if not db:
        _POS_INDEX_CACHE[lang_code] = {}
        return {}
    per_word: Dict[str, Set[str]] = defaultdict(set)
    for members in db.values():
        for member, pos in members:
            lbl = _POS_LABELS.get(pos)
            if lbl:
                per_word[member].add(lbl)
    priority = ("adj.", "adv.", "v.", "n.")
    index: Dict[str, str] = {}
    for w, poses in per_word.items():
        index[w] = next((p for p in priority if p in poses), sorted(poses)[0])
    _POS_INDEX_CACHE[lang_code] = index
    return index


_WORD_POS_CACHE: Dict[Tuple[str, str], Optional[str]] = {}


def lookup_word_pos(word: str, lang_code: str = "en") -> Optional[str]:
    """
    Tek bir kelimenin türünü yüklü sözlükten (ve açık dilbilgisi eklerinden) bulur.
    Dönüş: 'adj.' | 'v.' | 'n.' | 'adv.' | 'prep.' | 'conj.' | 'pron.' | None (bilinmiyorsa -> '?')
    """
    raw = (word or "").strip()
    if not raw or " " in raw:
        return None
    term = _tr_lower(raw) if lang_code == "tr" else raw.lower()
    if len(term) < 2 or not any(ch.isalpha() for ch in term):
        return None
    cache_key = (lang_code, term)
    if cache_key in _WORD_POS_CACHE:
        return _WORD_POS_CACHE[cache_key]
    res = _lookup_word_pos_uncached(term, lang_code)
    if res is None:
        # Kesme işareti eki (student's -> student, Ali'nin -> ali)
        for apos in ("'", "\u2019", "\u2018", "`"):
            if apos in term:
                stem = term.split(apos, 1)[0]
                if len(stem) >= 2:
                    res = _lookup_word_pos_uncached(stem, lang_code)
                    if res is not None:
                        break
    if res is None:
        # Satır sonu tire bölünmesi (app-roximate -> approximate)
        for hyph in ("-", "\u2010", "\u2011", "\u00ad"):
            if hyph in term:
                joined = term.replace(hyph, "")
                if len(joined) >= 2 and joined != term:
                    res = _lookup_word_pos_uncached(joined, lang_code)
                    if res is not None:
                        break
    if len(_WORD_POS_CACHE) > 16384:
        _WORD_POS_CACHE.clear()
    _WORD_POS_CACHE[cache_key] = res
    return res


def _lookup_word_pos_uncached(term: str, lang_code: str) -> Optional[str]:

    if lang_code == "tr":
        if term in _TR_CLOSED_POS:
            return _TR_CLOSED_POS[term]
        if len(term) >= 5 and term.endswith(("mak", "mek")):
            return "v."
        for suffixes, pos_lbl in _TR_DERIV_RULES:
            for suf in suffixes:
                if suf == "k" or len(suf) < 2:
                    continue
                if term.endswith(suf) and len(term) - len(suf) >= 3:
                    return pos_lbl
        return None

    if lang_code == "en":
        if term in _EN_CLOSED_POS:
            return _EN_CLOSED_POS[term]
        idx = _load_pos_index("en")
        if term in idx:
            return idx[term]
        # Yaygın İngilizce çekimleri köke indirip sözlükten bak
        if term.endswith("ies") and len(term) >= 5:
            stem = term[:-3] + "y"
            if stem in idx:
                return idx[stem]
        for suf in ("es", "s", "ed", "ing", "er", "est"):
            if term.endswith(suf) and len(term) - len(suf) >= 3:
                stem = term[: -len(suf)]
                for cand in (stem, stem + "e", stem[:-1] if len(stem) >= 4 and stem[-1] == stem[-2] else ""):
                    if cand and cand in idx:
                        return "v." if suf in ("ed", "ing") and idx[cand] == "v." else idx[cand]
                if suf == "ied" and len(term) >= 5 and (term[:-3] + "y") in idx:
                    return idx[term[:-3] + "y"]
        if term.endswith("ied") and len(term) >= 5 and (term[:-3] + "y") in idx:
            return idx[term[:-3] + "y"]
        # Açık türetim ekleri
        if term.endswith("ly") and len(term) >= 5 and term not in _EN_LY_NOT_ADV:
            return "adv."
        if any(term.endswith(s) and len(term) - len(s) >= 3 for s in _EN_NOUN_SUFFIXES):
            return "n."
        if any(term.endswith(s) and len(term) - len(s) >= 3 for s in _EN_ADJ_SUFFIXES):
            return "adj."
        if any(term.endswith(s) and len(term) - len(s) >= 3 for s in _EN_VERB_SUFFIXES):
            return "v."
        return None

    # Diğer indirilen OMW sözlükleri (fra, spa, ita, jpn vb.)
    idx = _load_pos_index(lang_code)
    return idx.get(term)
