<p align="center">
  <img src="app_icon.png" width="96" alt="icon">
</p>

<h1 align="center">PDF Batch Commenter</h1>

<p align="center">
  Add a comment to every occurrence of a word or phrase across all pages of a PDF in one click, and bulk-edit existing annotations effortlessly.
</p>

<p align="center">
  <strong>English</strong> | <a href="README.tr.md">Türkçe</a>
</p>

---

## What It Does

**PDF Batch Commenter** (`PDF Toplu Yorum`) is a fast, lightweight Windows desktop application built with Python, Tkinter, and PyMuPDF. Instead of manually highlighting and commenting on the same word dozens or hundreds of times across a long textbook, you enter a word and its note once — the app locates every occurrence across the PDF and writes standard ISO PDF annotations (`Highlight`, `Underline`, or `Sticky Note`) directly into the file. No paid PDF editor is required.

It is especially useful for building a personal vocabulary or glossary while reading English textbooks, academic papers, or foreign-language books.

---

## Screenshots

### Add Comments (with Search Scope & Live Document Summary)
![Add Comments Tab](docs/en-add-comments.png)

### Bulk Edit Comments (3-Level Tree, Filters & Sentence Context)
![Bulk Edit Comments Tab](docs/en-bulk-edit.png)

<details>
<summary><strong>View expanded 3-level tree &amp; live sentence context preview</strong></summary>

![Bulk Edit Expanded Tree and Sentence Context](docs/en-bulk-edit-expanded.jpg)

</details>

---

## Features

### Add Comments Tab
- **Clean Input & Style Controls:** Enter a word/phrase and comment (with helpful placeholders), pick a comment type (**Highlight Comment**, **Underline Comment**, or **Sticky Note**), choose from 5 colors (**Yellow**, **Green**, **Blue**, **Pink**, **Orange**), and set the author name.
- **Search Scope (with Live Explanation):** Choose between:
  - **Exact & inflected forms** — includes plurals and suffixed forms (e.g. `book → books`).
  - **Exact word only** — matches only the exact word; excludes inflected forms.
  - **Partial match (anywhere)** — matches occurrences inside other words as well (e.g. `art → start`).
- **Include Word Family & Add Word Type Tags (Optional):** Automatically matches derived forms (e.g. `approximate → approximately (adverb)`) and appends the word's grammatical category (`(adjective)`, `(verb)`, `(noun)`, `(adverb)`, `(preposition)`, `(conjunction)`, `(pronoun)`, or `(?)` when unknown) to the PDF comment — plus displays a live word-type badge beside the input box. English and Turkish work offline out of the box, and 12 additional languages (French, Japanese, Spanish, Italian, Portuguese, Arabic, Chinese, Dutch, Polish, Swedish, Finnish, Greek) can be downloaded via Open Multilingual Wordnet (OMW 1.4).
- **Case Sensitive & Page Range:** Toggle case sensitivity or limit processing to specific pages (e.g. `1-50` or `1-5, 10`, or leave blank for all pages).
- **Live Duplicate Warning & Word Type Badge:** Shows the detected word type beside the input box and warns you live if the word already has comments in the PDF (`⚠ This word already has N comment(s)`).
- **Live Document Summary Card:** Displays total pages, existing comments, unique word groups, and any queued pending changes for the loaded PDF.
- **Bulk Import:** Import vocabulary lists from exported Excel/CSV files or pasted `word = comment` lines (optionally keeping per-row colors and annotation types) in a single pass.

### Bulk Edit Comments Tab
- **3-Level Grouped Tree (Lazy-Loaded):** Organizes annotations by **searched word → exact spellings found → individual page occurrences**, expanding individual pages on demand so even thousands of annotations stay responsive.
- **Optional Word Type Column (`Show word types`), Search & Filters:** Toggle the **Show word types** checkbox to show or hide each word's grammatical category in the **Word Type** column on demand, filter live by keyword, annotation type, or color, and sort by any column header.
- **Sentence Context Preview (`◀` / `▶`):** Select any group or occurrence to inspect the surrounding sentence on that page and step through every match.
- **Bulk Update or Delete:** Change comment text, convert annotation types (`Highlight ↔ Underline ↔ Sticky Note`), recolor selected rows (the dropdown clearly marks the active setting as `(Current)`), or permanently delete selected comments.
- **Export:** Export your current list to **Excel / CSV** (`;`-delimited UTF-8 with BOM) or **Anki / Flashcard** (`.txt`) format.

### General
- **5-Step Undo:** Revert recent additions, edits, or deletions per PDF via `↩ Undo Last Action`.
- **Safe Saving While PDF Is Open:** If the target PDF is open in another viewer, changes are queued safely and written automatically the moment you close the PDF (persisted across app restarts, with optional *"Don't show this warning again"* checkboxes).
- **Fast on Large PDFs:** Optimized for 1,000+ page documents and thousands of annotations with in-memory word caching, page-level text extraction, dynamic multi-process scanning, and fast partial rescans after edits.
- **Smart Text Matching:** Handles Turkish `İ/i` and `I/ı` casing, line-break hyphenation (`intro-` + `duction`), and apostrophe stems (`Ali's`, `Ali'nin`).
- **Instant Bilingual UI (`EN | TR`):** Switch between English and Turkish on the fly in the top-right corner.

---

## Getting Started

### Option 1: Standalone `.exe` (Recommended)
1. Download `PDF-Batch-Commenter.exe` from the [Releases](https://github.com/rambosman07/PDF-Batch-Commenter/releases) page.
2. Double-click to run on Windows 10/11 — no Python installation required.

> [!NOTE]
> Because this open-source release is currently not signed with a commercial code-signing certificate, Windows SmartScreen may show an *"Unknown publisher"* prompt on first launch. Click **More info → Run anyway**, or verify the SHA-256 checksum on the Releases page / build from source below.

### Option 2: Run from Source
Requires Windows 10/11 and **Python 3.10+**.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

### Build `.exe`
```powershell
pip install -r requirements-dev.txt
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

### Run Tests
```powershell
python test_engine.py
python test_gui_settings.py
```

---

## Project Structure

| File | Description |
| :--- | :--- |
| `app.py` | Tkinter desktop GUI, tabs, live document summary, Undo stack, and background workers |
| `pdf_engine.py` | Core PyMuPDF search, annotation creation/editing/deletion, parallel scan, and sentence context extraction |
| `i18n.py` | Turkish (`tr`) and English (`en`) UI translations, labels, and localized POS tags |
| `word_families.py` | Offline word family & part-of-speech lookup + OMW 1.4 language pack downloader |
| `word_families.json.gz` | Bundled offline English WordNet word-family dataset |
| `synset_links.json.gz` | Bundled synset links used when building downloaded OMW language dictionaries |
| `vocab_io.py` | Excel/CSV and Anki flashcard export + batch list parser |
| `pending_store.py` | Persistent queue for changes made while the target PDF is open |
| `settings_store.py` | Persistent user preferences stored in `%APPDATA%` |
| `build_exe.ps1` | PowerShell build script for packaging a standalone single-file executable |
| `PDF-Batch-Commenter.spec` | PyInstaller build specification bundling dictionary data, version info, and app icons |
| `version_info.txt` | Windows PE version and product metadata (`PDF Batch Commenter`) |
| `.github/workflows/build.yml` | GitHub Actions workflow running tests and building the Windows `.exe` + SHA-256 checksum |
| `docs/` | English and Turkish application screenshots used in the READMEs |
| `test_engine.py` | Unit tests for the PDF engine, matching rules, word families, and pending queue |
| `test_gui_settings.py` | UI state, tree grouping, context navigation, Undo, and localization tests |
| `app_icon.ico` / `app_icon.png` | Multi-resolution application icons for Windows shell and window titlebars |

---

## AI Assistance

This project was designed, directed, and reviewed by **Hasan Osman**, and developed with the assistance of an AI coding assistant (**Google Antigravity**) for writing code, debugging, automated testing, and refining UI copy. All features and builds were tested and verified by the author.

---

## Credits & License

- Built with [PyMuPDF](https://github.com/pymupdf/PyMuPDF) (AGPL-3.0).
- English word families are derived from Princeton [WordNet](https://wordnet.princeton.edu/); downloadable language packs use [Open Multilingual Wordnet (OMW 1.4)](https://omwn.org/).
- Licensed under **GNU AGPL-3.0** (required by PyMuPDF's AGPL-3.0 license) — see [LICENSE](LICENSE).
- Author: **Hasan Osman** ([@rambosman07](https://github.com/rambosman07)).
