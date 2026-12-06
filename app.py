"""
PDF Toplu Yorum — Windows Masaüstü Uygulaması (TR / EN)
"""

from __future__ import annotations

import ctypes
import getpass
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

from i18n import (
    ALL_POS_EQUIVALENTS,
    ANNOT_SHORT_LABELS,
    COLOR_LABELS,
    DICT_LANG_NAMES,
    MATCH_MODE_HINTS,
    MATCH_MODE_LABELS,
    STYLE_LABELS,
    localize_pos,
    t,
)
from pdf_engine import (
    ANNOT_TYPE_HIGHLIGHT,
    ANNOT_TYPE_STICKY_NOTE,
    ANNOT_TYPE_UNDERLINE,
    COMMENT_COLORS,
    ExistingComment,
    _strip_punct,
    _words_equal_ci,
    apply_batch_comments_to_pdf,
    apply_comments_to_pdf,
    color_name_from_rgb,
    extract_context_snippet,
    get_pdf_page_count,
    parse_page_range,
    replace_comments_batch,
    scan_existing_comments,
)
from pending_store import (
    RESULT_APPLIED,
    RESULT_ERROR,
    RESULT_GONE,
    file_signature,
    finalize_entry,
    load_pending,
    save_pending,
)
from settings_store import load_settings, save_settings
from vocab_io import (
    export_vocab_anki,
    export_vocab_csv,
    parse_vocab_file,
    parse_vocab_text,
)
from word_families import (
    SUPPORTED_LANGUAGES,
    download_language_dict,
    is_language_installed,
    lookup_word_pos,
)

STYLE_CODES = [ANNOT_TYPE_HIGHLIGHT, ANNOT_TYPE_UNDERLINE, ANNOT_TYPE_STICKY_NOTE]
MATCH_MODE_CODES = ["prefix", "exact", "substring"]
COLOR_KEYS = list(COMMENT_COLORS.keys())

COLOR_HEX = {
    "Sarı": "#FFEB3B",
    "Yeşil": "#8CED8C",
    "Mavi": "#87CEFA",
    "Pembe": "#FFADC7",
    "Turuncu": "#FFB84D",
}


_ALL_POS_TAGS = sorted(
    {tg for vals in ALL_POS_EQUIVALENTS.values() for tg in vals},
    key=len,
    reverse=True,
)
_POS_SUFFIX_RE = re.compile(
    r"\s*\((" + "|".join(re.escape(s) for s in _ALL_POS_TAGS) + r")\)\s*$",
    re.IGNORECASE,
)
_EDGE_PUNCT_RE = re.compile(r"^[\W_]+|[\W_]+$", re.UNICODE)


def _split_pos_suffix(comment: str) -> tuple:
    m = _POS_SUFFIX_RE.search(comment)
    if m:
        return comment[: m.start()].strip(), m.group(1)
    return comment.strip(), None


def _word_root_prefix(word: str) -> str:
    tokens = [_EDGE_PUNCT_RE.sub("", tok).lower() for tok in (word or "").split()]
    tokens = [t for t in tokens if t]
    # PDF'te komşu tek harfli sembol/harf taşmalarını (ör. "f approximately", "f f quantities", "g Substance") atla
    for tok in tokens:
        if len(tok) >= 2:
            return tok[:3] if len(tok) >= 3 else tok
    clean = _EDGE_PUNCT_RE.sub("", word or "").lower()
    return clean[:3] if len(clean) >= 3 else clean


def _rgb_to_hex(rgb: Optional[tuple]) -> str:
    if not rgb or len(rgb) != 3:
        return "#FFFFFF"
    r, g, b = (max(0, min(255, int(round(v * 255)))) for v in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


class PdfBatchCommentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        # Ekran boyutuna uygun en-boy oranı (Durum bölümü her zaman görünür)
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        win_w = min(880, max(760, sw - 120))
        win_h = min(680, max(580, sh - 100))
        pos_x = max(0, (sw - win_w) // 2)
        pos_y = max(0, (sh - win_h) // 2 - 15)
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.minsize(760, 580)
        self.configure(bg="#F5F7FA")
        self._apply_window_icon()

        self.settings = load_settings()
        self.ui_lang: str = self.settings.get("ui_lang") if self.settings.get("ui_lang") in ("tr", "en") else "en"
        self._settings_ready = False

        self.existing_comments: List[ExistingComment] = []
        self.last_output_path: Optional[str] = None
        self.pending_saves: Dict[str, dict] = load_pending()
        self._poll_job: Optional[str] = None
        self._progress_reset_job: Optional[str] = None
        self._filter_job: Optional[str] = None
        self._polling = False

        self.selected_style_code: str = ANNOT_TYPE_HIGHLIGHT
        self.selected_color_key: str = "Sarı"
        self.selected_match_mode: str = "prefix"
        self.replace_style_code: Optional[str] = None
        self.replace_color_key: Optional[str] = None
        self._selected_current_style: Optional[str] = None
        self._selected_current_color: Optional[str] = None
        self._selected_color_hex: str = "#FFFFFF"
        self._has_tree_selection: bool = False
        self._reselect_target: Optional[tuple] = None
        self._syncing_ctx_select: bool = False
        self._scan_gen: int = 0
        self._scanned_pdf_path: Optional[str] = None
        self._pdf_page_count: int = 0
        self._unique_group_count: int = 0
        self._dirty_scan_pages: set[int] = set()
        self._lazy_children: Dict[str, tuple] = {}
        self.filter_style_code: Optional[str] = None
        self.filter_color_key: Optional[str] = None
        self._visible_export_rows: List[dict] = []
        self._ctx_occurrences: List[tuple] = []
        self._ctx_pos: int = 0
        self._ctx_req_id: int = 0
        self._undo_dir: str = tempfile.mkdtemp(prefix="pty_undo_")
        self._undo_stacks: Dict[str, List[dict]] = {}
        self.lang_code: str = "en"

        self._setup_styles()
        self._build_ui()
        self._restore_settings()
        self._apply_ui_language()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if self.pending_saves:
            names = ", ".join(Path(p).name for p in self.pending_saves)
            self.status_var.set(self._t("status_pending_loaded", names=names))
            self._poll_job = self.after(300, self._poll_pending_saves)

    def _t(self, key: str, **kwargs: object) -> str:
        return t(self.ui_lang, key, **kwargs)

    def _setup_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except tk.TclError:
            style.theme_use("clam")

        style.configure("TFrame", background="#F5F7FA")
        style.configure("Card.TLabelframe", background="#FFFFFF", padding=(10, 7))
        style.configure(
            "Card.TLabelframe.Label",
            background="#F5F7FA",
            foreground="#1F2937",
            font=("Segoe UI", 9, "bold"),
        )
        style.configure("TLabel", background="#FFFFFF", foreground="#1F2937", font=("Segoe UI", 9))
        style.configure("Bg.TLabel", background="#F5F7FA", foreground="#4B5563", font=("Segoe UI", 9))
        style.configure(
            "Title.TLabel",
            background="#F5F7FA",
            foreground="#111827",
            font=("Segoe UI", 13, "bold"),
        )
        style.configure("TCheckbutton", background="#FFFFFF", font=("Segoe UI", 9))
        style.configure("TButton", font=("Segoe UI", 9), padding=(10, 4))
        style.configure("Primary.TButton", font=("Segoe UI", 9, "bold"), padding=(14, 5))
        style.configure(
            "Danger.TButton",
            foreground="#B91C1C",
            font=("Segoe UI", 9, "bold"),
            padding=(10, 5),
        )
        style.configure(
            "Green.Horizontal.TProgressbar",
            troughcolor="#E5E7EB",
            background="#10B981",
            thickness=6,
        )

    def _make_accent_btn(
        self,
        parent: tk.Widget,
        bg: str,
        hover_bg: str,
        fg: str,
        command: object,
        disabled_bg: str = "#CBD5E1",
        disabled_fg: str = "#FFFFFF",
        border_color: Optional[str] = None,
    ) -> tk.Button:
        btn = tk.Button(
            parent,
            bg=bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground=fg,
            disabledforeground=disabled_fg,
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            borderwidth=0,
            highlightthickness=1 if border_color else 0,
            highlightbackground=border_color or bg,
            highlightcolor=border_color or bg,
            padx=12,
            pady=6,
            cursor="hand2",
            command=command,
        )
        btn._normal_bg = bg  # type: ignore[attr-defined]
        btn._hover_bg = hover_bg  # type: ignore[attr-defined]
        btn._disabled_bg = disabled_bg  # type: ignore[attr-defined]

        def _on_enter(_e: object) -> None:
            if str(btn.cget("state")) == "normal":
                btn.configure(bg=hover_bg)

        def _on_leave(_e: object) -> None:
            if str(btn.cget("state")) == "normal":
                btn.configure(bg=bg)

        btn.bind("<Enter>", _on_enter)
        btn.bind("<Leave>", _on_leave)
        return btn

    def _set_accent_btn_state(self, btn: tk.Button, state: str) -> None:
        if state == "disabled":
            btn.configure(state="disabled", bg=btn._disabled_bg, cursor="arrow")  # type: ignore[attr-defined]
        else:
            btn.configure(state="normal", bg=btn._normal_bg, cursor="hand2")  # type: ignore[attr-defined]

    def _build_ui(self) -> None:
        container = ttk.Frame(self, padding=(14, 10))
        container.pack(fill=tk.BOTH, expand=True)

        # Üst başlık + sağ üstte TR | EN dil seçici
        header = ttk.Frame(container)
        header.pack(fill=tk.X, pady=(0, 6))
        header.columnconfigure(0, weight=1)

        title_col = ttk.Frame(header)
        title_col.grid(row=0, column=0, sticky="w")
        self.lbl_app_title = ttk.Label(title_col, style="Title.TLabel")
        self.lbl_app_title.pack(anchor=tk.W)
        self.lbl_app_subtitle = ttk.Label(title_col, style="Bg.TLabel")
        self.lbl_app_subtitle.pack(anchor=tk.W, pady=(1, 0))

        self.btn_undo = ttk.Button(header, command=self._undo_last_action, state="disabled")
        self.btn_undo.grid(row=0, column=1, sticky="ne", padx=(10, 0))

        lang_switch = tk.Frame(header, bg="#E5E7EB", padx=2, pady=2)
        lang_switch.grid(row=0, column=2, sticky="ne", padx=(8, 0))
        self.btn_lang_en = tk.Button(
            lang_switch,
            text="EN",
            width=4,
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            cursor="hand2",
            command=lambda: self._switch_ui_lang("en"),
        )
        self.btn_lang_en.pack(side=tk.LEFT, padx=(0, 2))
        self.btn_lang_tr = tk.Button(
            lang_switch,
            text="TR",
            width=4,
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            cursor="hand2",
            command=lambda: self._switch_ui_lang("tr"),
        )
        self.btn_lang_tr.pack(side=tk.LEFT)

        # PDF Dosyası
        self.file_frame = ttk.LabelFrame(container, style="Card.TLabelframe")
        self.file_frame.pack(fill=tk.X, pady=(0, 6))
        self.file_frame.columnconfigure(0, weight=1)

        self.pdf_path_var = tk.StringVar()
        ttk.Entry(self.file_frame, textvariable=self.pdf_path_var, font=("Segoe UI", 9)).grid(
            row=0, column=0, sticky="ew", padx=(0, 8)
        )
        self.btn_select_pdf = ttk.Button(self.file_frame, command=self._select_pdf)
        self.btn_select_pdf.grid(row=0, column=1, padx=(0, 6))
        self.open_result_btn = ttk.Button(
            self.file_frame,
            command=self._open_last_output,
            state="disabled",
        )
        self.open_result_btn.grid(row=0, column=2)
        self.pdf_path_var.trace_add("write", lambda *_: self._sync_open_pdf_btn())

        # Durum alanı EN ALTTA sabitlenir (küçük ekranlarda bile asla kaybolmaz)
        self.status_frame = ttk.LabelFrame(container, style="Card.TLabelframe")
        self.status_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        prog_row = tk.Frame(self.status_frame, bg="#FFFFFF")
        prog_row.pack(fill=tk.X, pady=(0, 4))
        prog_row.columnconfigure(0, weight=1)

        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_bar = ttk.Progressbar(
            prog_row,
            variable=self.progress_var,
            maximum=100.0,
            mode="determinate",
            style="Green.Horizontal.TProgressbar",
        )
        self.progress_bar.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.progress_pct_var = tk.StringVar(value="")
        ttk.Label(
            prog_row,
            textvariable=self.progress_pct_var,
            width=6,
            anchor="e",
            foreground="#059669",
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=1, sticky="e")

        self.status_var = tk.StringVar()
        ttk.Label(
            self.status_frame,
            textvariable=self.status_var,
            wraplength=810,
            justify=tk.LEFT,
            foreground="#1F2937",
        ).pack(anchor=tk.W, fill=tk.X)

        # Sekmeler (kalan tüm alanı kaplar)
        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        self.tab_add = ttk.Frame(self.notebook, padding=(6, 6))
        self.tab_replace = ttk.Frame(self.notebook, padding=(6, 6))
        self.notebook.add(self.tab_add, text="")
        self.notebook.add(self.tab_replace, text="")
        self._build_replace_tab(self.tab_replace)

        # Yorum Ekle ana gövde: Sol = Kelime & Yorum, Sağ = Arama Ayarları & İşlem
        add_split = ttk.Frame(self.tab_add)
        add_split.pack(fill=tk.BOTH, expand=True)
        add_split.columnconfigure(0, weight=1)
        add_split.columnconfigure(1, weight=0)
        add_split.rowconfigure(0, weight=1)

        # SOL: Kelime ve Yorum
        self.form_frame = ttk.LabelFrame(add_split, style="Card.TLabelframe")
        self.form_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.form_frame.columnconfigure(1, weight=1)
        self.form_frame.rowconfigure(2, weight=1)

        self.lbl_word = ttk.Label(self.form_frame)
        self.lbl_word.grid(row=0, column=0, sticky="w", padx=(0, 10), pady=(0, 2))
        word_row = tk.Frame(self.form_frame, bg="#FFFFFF")
        word_row.grid(row=0, column=1, columnspan=3, sticky="ew", pady=(0, 2))
        word_row.columnconfigure(0, weight=1)

        self.word_var = tk.StringVar()
        self.word_var.trace_add("write", lambda *_: self._on_word_var_change())
        self.word_entry = ttk.Entry(word_row, textvariable=self.word_var, font=("Segoe UI", 10))
        self.word_entry.grid(row=0, column=0, sticky="ew")
        self._lbl_word_ph = tk.Label(
            self.word_entry,
            text="",
            fg="#9CA3AF",
            bg="#FFFFFF",
            font=("Segoe UI", 9),
            cursor="xterm",
        )
        self._lbl_word_ph.bind("<Button-1>", lambda _e: self.word_entry.focus_set())
        self.word_entry.bind("<FocusIn>", lambda _e: self._refresh_placeholders())
        self.word_entry.bind("<FocusOut>", lambda _e: self._refresh_placeholders())

        self.word_pos_var = tk.StringVar(value="")
        self.lbl_word_pos = tk.Label(
            word_row,
            textvariable=self.word_pos_var,
            bg="#FFFFFF",
            fg="#1D4ED8",
            font=("Segoe UI", 8, "bold"),
            padx=6,
            pady=1,
        )
        self.lbl_word_pos.grid(row=0, column=1, sticky="e", padx=(6, 0))

        self.word_exists_var = tk.StringVar()
        self.lbl_word_exists = ttk.Label(
            self.form_frame,
            textvariable=self.word_exists_var,
            foreground="#B45309",
            font=("Segoe UI", 8, "bold"),
        )
        self.lbl_word_exists.grid(row=1, column=1, columnspan=3, sticky="w", pady=(0, 4))

        self.lbl_comment = ttk.Label(self.form_frame)
        self.lbl_comment.grid(row=2, column=0, sticky="nw", padx=(0, 10), pady=(2, 6))
        self.comment_border = tk.Frame(
            self.form_frame,
            bg="#FFFFFF",
            highlightthickness=1,
            highlightbackground="#CBD5E1",
            highlightcolor="#2563EB",
        )
        self.comment_border.grid(row=2, column=1, columnspan=3, sticky="nsew", pady=(0, 6))
        self.comment_border.columnconfigure(0, weight=1)
        self.comment_border.rowconfigure(0, weight=1)

        self.comment_text = tk.Text(
            self.comment_border,
            height=5,
            font=("Segoe UI", 9),
            wrap=tk.WORD,
            relief=tk.FLAT,
            borderwidth=0,
            highlightthickness=0,
            bg="#FFFFFF",
            fg="#1F2937",
            padx=7,
            pady=5,
        )
        self.comment_text.grid(row=0, column=0, sticky="nsew")
        self._lbl_comment_ph = tk.Label(
            self.comment_text,
            text="",
            fg="#9CA3AF",
            bg="#FFFFFF",
            font=("Segoe UI", 9),
            cursor="xterm",
        )
        self._lbl_comment_ph.bind("<Button-1>", lambda _e: self.comment_text.focus_set())
        self.comment_text.bind("<FocusIn>", self._on_comment_focus_in)
        self.comment_text.bind("<FocusOut>", self._on_comment_focus_out)
        self.comment_text.bind("<KeyRelease>", lambda _e: self._refresh_placeholders())
        comment_scroll = ttk.Scrollbar(
            self.comment_border, orient=tk.VERTICAL, command=self.comment_text.yview
        )
        comment_scroll.grid(row=0, column=1, sticky="ns")
        self.comment_text.configure(yscrollcommand=comment_scroll.set)

        self.lbl_style = ttk.Label(self.form_frame)
        self.lbl_style.grid(row=3, column=0, sticky="w", padx=(0, 10), pady=(0, 6))
        self.style_var = tk.StringVar()
        self.style_combo = ttk.Combobox(
            self.form_frame,
            textvariable=self.style_var,
            state="readonly",
            font=("Segoe UI", 9),
        )
        self.style_combo.grid(row=3, column=1, sticky="ew", padx=(0, 10), pady=(0, 6))
        self.style_combo.bind("<<ComboboxSelected>>", self._on_style_selected)

        self.lbl_color = ttk.Label(self.form_frame)
        self.lbl_color.grid(row=3, column=2, sticky="w", padx=(0, 6), pady=(0, 6))
        color_wrap = tk.Frame(self.form_frame, bg="#FFFFFF")
        color_wrap.grid(row=3, column=3, sticky="e", pady=(0, 6))

        self.color_var = tk.StringVar()
        self.color_combo = ttk.Combobox(
            color_wrap,
            textvariable=self.color_var,
            state="readonly",
            width=10,
            font=("Segoe UI", 9),
        )
        self.color_combo.pack(side=tk.LEFT)
        self.color_combo.bind("<<ComboboxSelected>>", self._on_color_selected)

        self.color_swatch = tk.Label(
            color_wrap,
            width=3,
            bg=COLOR_HEX["Sarı"],
            relief=tk.SOLID,
            borderwidth=1,
        )
        self.color_swatch.pack(side=tk.LEFT, padx=(6, 0))

        self.lbl_author = ttk.Label(self.form_frame)
        self.lbl_author.grid(row=4, column=0, sticky="w", padx=(0, 10), pady=(0, 2))
        self.author_var = tk.StringVar(value=getpass.getuser())
        ttk.Entry(self.form_frame, textvariable=self.author_var, font=("Segoe UI", 9)).grid(
            row=4, column=1, columnspan=3, sticky="ew", pady=(0, 2)
        )

        self.batch_import_btn = ttk.Button(
            self.form_frame,
            command=self._open_batch_import_dialog,
        )
        self.batch_import_btn.grid(row=5, column=0, columnspan=4, sticky="w", pady=(8, 0))

        # SAĞ: Eşleştirme Seçenekleri + İşlem Butonları
        self.match_panel = ttk.LabelFrame(add_split, style="Card.TLabelframe")
        self.match_panel.grid(row=0, column=1, sticky="ns")
        self.match_panel.configure(width=300)
        self.match_panel.grid_propagate(False)
        self.match_panel.columnconfigure(0, weight=1)
        self.match_panel.rowconfigure(9, weight=1)

        self.word_family_var = tk.BooleanVar(value=True)
        self.case_sensitive_var = tk.BooleanVar(value=False)
        self.page_range_var = tk.StringVar(value="")

        self.lbl_match_mode = ttk.Label(self.match_panel, font=("Segoe UI", 8))
        self.lbl_match_mode.grid(row=0, column=0, sticky="w", pady=(0, 2))

        self.match_mode_var = tk.StringVar()
        self.match_mode_combo = ttk.Combobox(
            self.match_panel,
            textvariable=self.match_mode_var,
            state="readonly",
            font=("Segoe UI", 8),
        )
        self.match_mode_combo.grid(row=1, column=0, sticky="ew", pady=(0, 2))
        self.match_mode_combo.bind("<<ComboboxSelected>>", self._on_match_mode_selected)

        self.lbl_match_mode_hint = ttk.Label(
            self.match_panel,
            foreground="#6B7280",
            font=("Segoe UI", 7),
            wraplength=255,
            justify=tk.LEFT,
        )
        self.lbl_match_mode_hint.grid(row=2, column=0, sticky="w", pady=(0, 6))

        self.chk_family = tk.Checkbutton(
            self.match_panel,
            variable=self.word_family_var,
            bg="#FFFFFF",
            activebackground="#FFFFFF",
            font=("Segoe UI", 8),
            justify=tk.LEFT,
            anchor="nw",
            wraplength=255,
        )
        self.chk_family.grid(row=3, column=0, sticky="ew", pady=(0, 3))

        dict_row = tk.Frame(self.match_panel, bg="#FFFFFF")
        dict_row.grid(row=4, column=0, sticky="ew", padx=(18, 0), pady=(0, 6))
        dict_row.columnconfigure(1, weight=1)

        self.lbl_dict_lang = ttk.Label(dict_row, font=("Segoe UI", 8))
        self.lbl_dict_lang.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.lang_combo_var = tk.StringVar()
        self.lang_combo = ttk.Combobox(
            dict_row,
            textvariable=self.lang_combo_var,
            state="readonly",
            width=14,
            font=("Segoe UI", 8),
        )
        self.lang_combo.grid(row=0, column=1, sticky="ew", padx=(0, 4))
        self.lang_combo.bind("<<ComboboxSelected>>", self._on_lang_selected)

        self.lang_action_wrap = tk.Frame(dict_row, bg="#FFFFFF")
        self.lang_action_wrap.grid(row=0, column=2, sticky="e")
        self.lang_dl_btn = ttk.Button(self.lang_action_wrap, command=self._download_selected_lang)
        self.lang_status_lbl = ttk.Label(self.lang_action_wrap, foreground="#059669", font=("Segoe UI", 8, "bold"))

        self.chk_case = tk.Checkbutton(
            self.match_panel,
            variable=self.case_sensitive_var,
            bg="#FFFFFF",
            activebackground="#FFFFFF",
            font=("Segoe UI", 8),
            justify=tk.LEFT,
            anchor="nw",
            wraplength=255,
        )
        self.chk_case.grid(row=5, column=0, sticky="ew", pady=(0, 6))

        self.lbl_page_range = ttk.Label(self.match_panel, font=("Segoe UI", 8))
        self.lbl_page_range.grid(row=6, column=0, sticky="w", pady=(0, 2))
        ttk.Entry(self.match_panel, textvariable=self.page_range_var, font=("Segoe UI", 9)).grid(
            row=7, column=0, sticky="ew", pady=(0, 2)
        )
        self.lbl_page_range_hint = ttk.Label(
            self.match_panel, foreground="#6B7280", font=("Segoe UI", 7)
        )
        self.lbl_page_range_hint.grid(row=8, column=0, sticky="w", pady=(0, 8))

        # Canlı Belge Özeti kartı (boşluğu anlamlı bilgiyle doldurur)
        self.doc_summary_card = tk.Frame(
            self.match_panel,
            bg="#EFF6FF",
            highlightthickness=1,
            highlightbackground="#BFDBFE",
            padx=10,
            pady=8,
        )
        self.doc_summary_card.grid(row=9, column=0, sticky="new", pady=(0, 8))
        self.lbl_doc_sum_title = tk.Label(
            self.doc_summary_card,
            bg="#EFF6FF",
            fg="#1E3A8A",
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self.lbl_doc_sum_title.pack(fill=tk.X, pady=(0, 4))
        self.doc_sum_line1_var = tk.StringVar()
        self.lbl_doc_sum_line1 = tk.Label(
            self.doc_summary_card,
            textvariable=self.doc_sum_line1_var,
            bg="#EFF6FF",
            fg="#1F2937",
            font=("Segoe UI", 8),
            anchor="w",
            justify=tk.LEFT,
            wraplength=240,
        )
        self.lbl_doc_sum_line1.pack(fill=tk.X, pady=(0, 2))
        self.doc_sum_line2_var = tk.StringVar()
        self.lbl_doc_sum_line2 = tk.Label(
            self.doc_summary_card,
            textvariable=self.doc_sum_line2_var,
            bg="#EFF6FF",
            fg="#4B5563",
            font=("Segoe UI", 8),
            anchor="w",
            justify=tk.LEFT,
            wraplength=240,
        )
        self.lbl_doc_sum_line2.pack(fill=tk.X, pady=(0, 2))
        self.doc_sum_line3_var = tk.StringVar()
        self.lbl_doc_sum_line3 = tk.Label(
            self.doc_summary_card,
            textvariable=self.doc_sum_line3_var,
            bg="#EFF6FF",
            fg="#6B7280",
            font=("Segoe UI", 8),
            anchor="w",
            justify=tk.LEFT,
            wraplength=240,
        )
        self.lbl_doc_sum_line3.pack(fill=tk.X)

        self.apply_btn = self._make_accent_btn(
            self.match_panel,
            bg="#2563EB",
            hover_bg="#1D4ED8",
            fg="#FFFFFF",
            disabled_bg="#93C5FD",
            command=self._apply_and_save,
        )
        self.apply_btn.grid(row=10, column=0, sticky="ew")

    def _build_replace_tab(self, parent: ttk.Frame) -> None:
        # Yan yana düzen: Sol = Tam boy büyük tablo, Sağ = Düzenleme paneli
        split = ttk.Frame(parent)
        split.pack(fill=tk.BOTH, expand=True)
        split.columnconfigure(0, weight=1)
        split.columnconfigure(1, weight=0)
        split.rowconfigure(0, weight=1)

        # SOL: Tam boy tablo + hızlı arama & tip/renk filtresi
        self.edit_box = ttk.LabelFrame(split, style="Card.TLabelframe")
        self.edit_box.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.edit_box.columnconfigure(0, weight=1)
        self.edit_box.rowconfigure(2, weight=1)

        top = tk.Frame(self.edit_box, bg="#FFFFFF")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        top.columnconfigure(1, weight=1)

        self.lbl_filter = ttk.Label(top)
        self.lbl_filter.grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.tree_filter_var = tk.StringVar()
        self.tree_filter_var.trace_add("write", lambda *_: self._schedule_tree_filter())
        ttk.Entry(top, textvariable=self.tree_filter_var, font=("Segoe UI", 9)).grid(
            row=0, column=1, sticky="ew", padx=(0, 6)
        )
        self.btn_refresh_list = ttk.Button(
            top, command=lambda: self._scan_current_pdf(show_progress=True)
        )
        self.btn_refresh_list.grid(row=0, column=2, sticky="e")

        flt_row = tk.Frame(self.edit_box, bg="#FFFFFF")
        flt_row.grid(row=1, column=0, sticky="ew", pady=(0, 6))

        self.lbl_filter_style = ttk.Label(flt_row, font=("Segoe UI", 8))
        self.lbl_filter_style.pack(side=tk.LEFT, padx=(0, 4))
        self.filter_style_var = tk.StringVar()
        self.filter_style_combo = ttk.Combobox(
            flt_row,
            textvariable=self.filter_style_var,
            state="readonly",
            width=11,
            font=("Segoe UI", 8),
        )
        self.filter_style_combo.pack(side=tk.LEFT, padx=(0, 8))
        self.filter_style_combo.bind("<<ComboboxSelected>>", self._on_filter_changed)

        self.lbl_filter_color = ttk.Label(flt_row, font=("Segoe UI", 8))
        self.lbl_filter_color.pack(side=tk.LEFT, padx=(0, 4))
        self.filter_color_var = tk.StringVar()
        self.filter_color_combo = ttk.Combobox(
            flt_row,
            textvariable=self.filter_color_var,
            state="readonly",
            width=9,
            font=("Segoe UI", 8),
        )
        self.filter_color_combo.pack(side=tk.LEFT)
        self.filter_color_combo.bind("<<ComboboxSelected>>", self._on_filter_changed)

        self.show_pos_col_var = tk.BooleanVar(value=False)
        self.chk_show_pos_col = tk.Checkbutton(
            flt_row,
            variable=self.show_pos_col_var,
            bg="#FFFFFF",
            activebackground="#FFFFFF",
            font=("Segoe UI", 8),
            command=self._on_show_pos_col_toggled,
        )
        self.chk_show_pos_col.pack(side=tk.LEFT, padx=(10, 6))

        self.btn_export = ttk.Button(flt_row, command=self._export_comments)
        self.btn_export.pack(side=tk.RIGHT)

        tree_wrap = tk.Frame(self.edit_box, bg="#FFFFFF")
        tree_wrap.grid(row=2, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)

        self._tree_sort_col = "word"
        self._tree_sort_reverse = False
        self.comment_tree = ttk.Treeview(
            tree_wrap,
            columns=("pos", "comment", "style", "color", "count", "pages"),
            show="tree headings",
            selectmode="extended",
            height=12,
        )
        self.comment_tree.heading("#0", command=lambda: self._sort_comment_tree("word"))
        for col in ("pos", "comment", "style", "color", "count", "pages"):
            self.comment_tree.heading(col, command=lambda c=col: self._sort_comment_tree(c))
        self.comment_tree.column("#0", width=130, minwidth=85, anchor="w", stretch=False)
        self.comment_tree.column("pos", width=76, minwidth=55, anchor="center", stretch=False)
        self.comment_tree.column("comment", width=170, minwidth=100, anchor="w", stretch=False)
        self.comment_tree.column("style", width=80, minwidth=60, anchor="center", stretch=False)
        self.comment_tree.column("color", width=68, minwidth=52, anchor="center", stretch=False)
        self.comment_tree.column("count", width=46, minwidth=38, anchor="center", stretch=False)
        self.comment_tree.column("pages", width=110, minwidth=70, anchor="w", stretch=True)
        self.comment_tree.grid(row=0, column=0, sticky="nsew")
        tree_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.comment_tree.yview)
        tree_scroll.grid(row=0, column=1, sticky="ns")
        tree_xscroll = ttk.Scrollbar(tree_wrap, orient=tk.HORIZONTAL, command=self.comment_tree.xview)
        tree_xscroll.grid(row=1, column=0, sticky="ew")
        self.comment_tree.configure(
            yscrollcommand=tree_scroll.set,
            xscrollcommand=tree_xscroll.set,
        )
        self.comment_tree.bind(
            "<Shift-MouseWheel>",
            lambda e: self.comment_tree.xview_scroll(int(-1 * (e.delta / 120)), "units"),
        )
        self.comment_tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.comment_tree.bind("<<TreeviewOpen>>", self._on_tree_open)
        self.comment_groups: Dict[str, dict] = {}

        # Cümle bağlamı önizleme şeridi (sadece seçilen tek sayfa anlık okunur)
        ctx_bar = tk.Frame(self.edit_box, bg="#F9FAFB", highlightbackground="#E5E7EB", highlightthickness=1)
        ctx_bar.grid(row=3, column=0, sticky="ew", pady=(5, 0))
        ctx_bar.columnconfigure(0, weight=1)

        self.ctx_text = tk.Text(
            ctx_bar,
            height=2,
            font=("Segoe UI", 8),
            bg="#F9FAFB",
            fg="#374151",
            wrap=tk.WORD,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            state="disabled",
            cursor="arrow",
        )
        self.ctx_text.tag_configure("meta", foreground="#059669", font=("Segoe UI", 8, "bold"))
        self.ctx_text.tag_configure("hit", background="#FEF08A", foreground="#111827", font=("Segoe UI", 8, "bold"))
        self.ctx_text.tag_configure("muted", foreground="#6B7280", font=("Segoe UI", 8))
        self.ctx_text.grid(row=0, column=0, sticky="ew")

        ctx_nav = tk.Frame(ctx_bar, bg="#F9FAFB")
        ctx_nav.grid(row=0, column=1, sticky="ns", padx=(4, 4), pady=2)
        self.btn_ctx_prev = tk.Button(
            ctx_nav,
            text="◀",
            width=3,
            font=("Segoe UI", 8),
            relief=tk.FLAT,
            bg="#E5E7EB",
            activebackground="#D1D5DB",
            fg="#111827",
            disabledforeground="#9CA3AF",
            cursor="hand2",
            state="disabled",
            command=lambda: self._step_context(-1),
        )
        self.btn_ctx_prev.pack(side=tk.LEFT)
        self.ctx_idx_var = tk.StringVar(value="")
        tk.Label(
            ctx_nav,
            textvariable=self.ctx_idx_var,
            bg="#F9FAFB",
            fg="#374151",
            font=("Segoe UI", 8, "bold"),
            width=7,
        ).pack(side=tk.LEFT, padx=2)
        self.btn_ctx_next = tk.Button(
            ctx_nav,
            text="▶",
            width=3,
            font=("Segoe UI", 8),
            relief=tk.FLAT,
            bg="#E5E7EB",
            activebackground="#D1D5DB",
            fg="#111827",
            disabledforeground="#9CA3AF",
            cursor="hand2",
            state="disabled",
            command=lambda: self._step_context(1),
        )
        self.btn_ctx_next.pack(side=tk.LEFT)

        self.lbl_edit_hint = ttk.Label(self.edit_box, foreground="#6B7280", font=("Segoe UI", 8))
        self.lbl_edit_hint.grid(row=4, column=0, sticky="w", pady=(3, 0))

        # SAĞ: Düzenleme paneli
        self.edit_panel = ttk.LabelFrame(split, style="Card.TLabelframe")
        self.edit_panel.grid(row=0, column=1, sticky="ns")
        self.edit_panel.configure(width=285)
        self.edit_panel.grid_propagate(False)
        self.edit_panel.columnconfigure(0, weight=1)
        self.edit_panel.rowconfigure(9, weight=1)

        self.sel_summary_var = tk.StringVar()
        self.lbl_sel_summary = ttk.Label(
            self.edit_panel,
            textvariable=self.sel_summary_var,
            foreground="#059669",
            font=("Segoe UI", 8, "bold"),
        )
        self.lbl_sel_summary.grid(row=0, column=0, sticky="w", pady=(0, 6))

        self.lbl_new_comment = ttk.Label(self.edit_panel)
        self.lbl_new_comment.grid(row=1, column=0, sticky="w", pady=(0, 3))
        self.new_comment_var = tk.StringVar()
        self.new_comment_entry = ttk.Entry(
            self.edit_panel, textvariable=self.new_comment_var, font=("Segoe UI", 10)
        )
        self.new_comment_entry.grid(row=2, column=0, sticky="ew", pady=(0, 8))

        self.lbl_new_style = ttk.Label(self.edit_panel)
        self.lbl_new_style.grid(row=3, column=0, sticky="w", pady=(0, 3))
        self.replace_style_var = tk.StringVar()
        self.replace_style_combo = ttk.Combobox(
            self.edit_panel,
            textvariable=self.replace_style_var,
            state="readonly",
            font=("Segoe UI", 9),
        )
        self.replace_style_combo.grid(row=4, column=0, sticky="ew", pady=(0, 8))
        self.replace_style_combo.bind("<<ComboboxSelected>>", self._on_replace_style_selected)

        self.lbl_new_color = ttk.Label(self.edit_panel)
        self.lbl_new_color.grid(row=5, column=0, sticky="w", pady=(0, 3))
        rep_color_wrap = tk.Frame(self.edit_panel, bg="#FFFFFF")
        rep_color_wrap.grid(row=6, column=0, sticky="ew", pady=(0, 10))
        rep_color_wrap.columnconfigure(0, weight=1)

        self.replace_color_var = tk.StringVar()
        self.replace_color_combo = ttk.Combobox(
            rep_color_wrap,
            textvariable=self.replace_color_var,
            state="readonly",
            font=("Segoe UI", 9),
        )
        self.replace_color_combo.grid(row=0, column=0, sticky="ew")
        self.replace_color_combo.bind("<<ComboboxSelected>>", self._on_replace_color_selected)

        self.replace_color_swatch = tk.Label(
            rep_color_wrap,
            width=3,
            bg="#FFFFFF",
            relief=tk.SOLID,
            borderwidth=1,
        )
        self.replace_color_swatch.grid(row=0, column=1, padx=(6, 0))

        edit_btns = tk.Frame(self.edit_panel, bg="#FFFFFF")
        edit_btns.grid(row=10, column=0, sticky="ew", pady=(6, 0))
        edit_btns.columnconfigure(0, weight=1)
        edit_btns.columnconfigure(1, weight=1)

        self.replace_btn = self._make_accent_btn(
            edit_btns,
            bg="#2563EB",
            hover_bg="#1D4ED8",
            fg="#FFFFFF",
            disabled_bg="#93C5FD",
            command=lambda: self._replace_comments(delete=False),
        )
        self.replace_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.delete_btn = self._make_accent_btn(
            edit_btns,
            bg="#FEF2F2",
            hover_bg="#FEE2E2",
            fg="#DC2626",
            disabled_bg="#F3F4F6",
            disabled_fg="#9CA3AF",
            border_color="#FCA5A5",
            command=lambda: self._replace_comments(delete=True),
        )
        self.delete_btn.grid(row=0, column=1, sticky="ew")

    # ---------------- Dil Değiştirme (TR / EN) ----------------

    def _switch_ui_lang(self, lang: str) -> None:
        if lang not in ("tr", "en") or lang == self.ui_lang:
            return
        self.ui_lang = lang
        self._apply_ui_language()
        self._save_settings_now()

    def _apply_ui_language(self) -> None:
        lang = self.ui_lang
        self.title(self._t("window_title"))
        self.lbl_app_title.configure(text=self._t("app_title"))
        self.lbl_app_subtitle.configure(text=self._t("app_subtitle"))

        # TR / EN aktif buton stili
        active_bg, active_fg = "#1F2937", "#FFFFFF"
        idle_bg, idle_fg = "#E5E7EB", "#374151"
        self.btn_lang_tr.configure(
            bg=active_bg if lang == "tr" else idle_bg,
            fg=active_fg if lang == "tr" else idle_fg,
        )
        self.btn_lang_en.configure(
            bg=active_bg if lang == "en" else idle_bg,
            fg=active_fg if lang == "en" else idle_fg,
        )

        # Bölümler ve sekmeler
        self.file_frame.configure(text=self._t("sec_pdf"))
        self.btn_select_pdf.configure(text=self._t("btn_select_pdf"))
        self.btn_undo.configure(text=self._t("btn_undo"))
        self.notebook.tab(self.tab_add, text=self._t("tab_add"))
        self.notebook.tab(self.tab_replace, text=self._t("tab_edit"))
        self.form_frame.configure(text=self._t("sec_add_form"))
        self.match_panel.configure(text=self._t("sec_match_opts"))
        self.status_frame.configure(text=self._t("sec_status"))
        self.edit_box.configure(text=self._t("sec_edit_box"))
        self.edit_panel.configure(text=self._t("sec_edit_panel"))
        self.lbl_filter.configure(text=self._t("lbl_filter"))
        self.lbl_filter_style.configure(text=self._t("lbl_filter_style"))
        self.lbl_filter_color.configure(text=self._t("lbl_filter_color"))
        self.chk_show_pos_col.configure(text=self._t("chk_show_pos_col"))

        # Yorum Ekle etiketleri
        self.lbl_word.configure(text=self._t("lbl_word"))
        self._lbl_word_ph.configure(text=self._t("ph_word"))
        self.lbl_comment.configure(text=self._t("lbl_comment"))
        self._lbl_comment_ph.configure(text=self._t("ph_comment"))
        self._refresh_placeholders()
        self.lbl_style.configure(text=self._t("lbl_style"))
        self.lbl_color.configure(text=self._t("lbl_color"))
        self.lbl_author.configure(text=self._t("lbl_author"))
        self.lbl_match_mode.configure(text=self._t("lbl_match_mode"))
        self.chk_family.configure(text=self._t("chk_family"))
        self.lbl_dict_lang.configure(text=self._t("lbl_dict_lang"))
        self.chk_case.configure(text=self._t("chk_case"))
        self.lbl_page_range.configure(text=self._t("lbl_page_range"))
        self.lbl_page_range_hint.configure(text=self._t("page_range_hint"))
        self.lbl_doc_sum_title.configure(text=self._t("doc_summary_title"))
        self.open_result_btn.configure(text=self._t("btn_open_pdf"))
        self.apply_btn.configure(text=self._t("btn_apply"))
        self.batch_import_btn.configure(text=self._t("btn_batch_import"))

        # Yorumları Toplu Düzenle etiketleri
        self.lbl_edit_hint.configure(text=self._t("edit_hint"))
        self.btn_refresh_list.configure(text=self._t("btn_refresh_list"))
        self.btn_export.configure(text=self._t("btn_export"))
        self.lbl_new_comment.configure(text=self._t("lbl_new_comment"))
        self.lbl_new_style.configure(text=self._t("lbl_new_style"))
        self.lbl_new_color.configure(text=self._t("lbl_new_color"))
        self.replace_btn.configure(text=self._t("btn_save_changes"))
        self.delete_btn.configure(text=self._t("btn_delete_selected"))

        # Combobox listelerini güncelle
        self._refresh_style_and_color_combos()
        self._refresh_lang_combo()
        self._update_tree_heading_arrows()
        self._sync_pos_column_visibility()
        self._populate_comment_tree()
        self._update_selection_summary()
        self._update_word_exists_hint()
        self._update_doc_summary_card()

        if not self.status_var.get() or self.status_var.get() in (
            t("tr", "status_ready"),
            t("en", "status_ready"),
        ):
            self.status_var.set(self._t("status_ready"))

    def _refresh_style_and_color_combos(self) -> None:
        lang = self.ui_lang
        style_map = STYLE_LABELS[lang]
        color_map = COLOR_LABELS[lang]
        keep = self._t("keep_existing")

        # Yorum Ekle - tip & renk
        self._style_label_to_code = {style_map[c]: c for c in STYLE_CODES}
        self.style_combo.configure(values=[style_map[c] for c in STYLE_CODES])
        self.style_var.set(style_map.get(self.selected_style_code, style_map[ANNOT_TYPE_HIGHLIGHT]))

        self._color_label_to_key = {color_map[k]: k for k in COLOR_KEYS}
        self.color_combo.configure(values=[color_map[k] for k in COLOR_KEYS])
        self.color_var.set(color_map.get(self.selected_color_key, color_map["Sarı"]))
        self.color_swatch.configure(bg=COLOR_HEX.get(self.selected_color_key, "#FFEB3B"))

        # Arama kapsamı
        mm_map = MATCH_MODE_LABELS[lang]
        self._match_mode_label_to_code = {mm_map[c]: c for c in MATCH_MODE_CODES}
        self.match_mode_combo.configure(values=[mm_map[c] for c in MATCH_MODE_CODES])
        self.match_mode_var.set(mm_map.get(self.selected_match_mode, mm_map["prefix"]))
        self._update_match_mode_hint()

        # Toplu Düzenle - tip & renk (satır seçilince gerçek mevcut değer + '(Mevcut)' gösterilir)
        cur_tag = self._t("current_suffix")
        short_styles = ANNOT_SHORT_LABELS[lang]
        if not self._has_tree_selection:
            placeholder = self._t("select_row_placeholder")
            self._rep_style_label_to_code = {placeholder: None}
            self.replace_style_combo.configure(values=[placeholder], state="disabled")
            self.replace_style_var.set(placeholder)

            self._rep_color_label_to_key = {placeholder: None}
            self.replace_color_combo.configure(values=[placeholder], state="disabled")
            self.replace_color_var.set(placeholder)

            self.new_comment_entry.configure(state="disabled")
            self._update_replace_color_swatch()
        else:
            self.new_comment_entry.configure(state="normal")
            self.replace_style_combo.configure(state="readonly")
            self.replace_color_combo.configure(state="readonly")

            cur_style = self._selected_current_style
            self._rep_style_label_to_code = {}
            if cur_style in STYLE_CODES:
                for c in STYLE_CODES:
                    lbl = f"{style_map[c]} {cur_tag}" if c == cur_style else style_map[c]
                    self._rep_style_label_to_code[lbl] = None if c == cur_style else c
                self.replace_style_combo.configure(values=list(self._rep_style_label_to_code.keys()))
                if self.replace_style_code and self.replace_style_code != cur_style and self.replace_style_code in style_map:
                    self.replace_style_var.set(style_map[self.replace_style_code])
                else:
                    self.replace_style_code = None
                    self.replace_style_var.set(f"{style_map[cur_style]} {cur_tag}")
            else:
                cur_lbl = (
                    f"{short_styles.get(cur_style, cur_style.title())} {cur_tag}"
                    if cur_style
                    else self._t("mixed_styles")
                )
                self._rep_style_label_to_code[cur_lbl] = None
                for c in STYLE_CODES:
                    self._rep_style_label_to_code[style_map[c]] = c
                self.replace_style_combo.configure(values=list(self._rep_style_label_to_code.keys()))
                self.replace_style_var.set(
                    style_map[self.replace_style_code] if self.replace_style_code in style_map else cur_lbl
                )

            cur_color = self._selected_current_color
            self._rep_color_label_to_key = {}
            if cur_color in COLOR_KEYS:
                for k in COLOR_KEYS:
                    lbl = f"{color_map[k]} {cur_tag}" if k == cur_color else color_map[k]
                    self._rep_color_label_to_key[lbl] = None if k == cur_color else k
                self.replace_color_combo.configure(values=list(self._rep_color_label_to_key.keys()))
                if self.replace_color_key and self.replace_color_key != cur_color and self.replace_color_key in color_map:
                    self.replace_color_var.set(color_map[self.replace_color_key])
                else:
                    self.replace_color_key = None
                    self.replace_color_var.set(f"{color_map[cur_color]} {cur_tag}")
            else:
                cur_c_lbl = (
                    f"{color_map['Diğer']} {cur_tag}"
                    if cur_color == "Diğer"
                    else self._t("mixed_colors")
                )
                self._rep_color_label_to_key[cur_c_lbl] = None
                for k in COLOR_KEYS:
                    self._rep_color_label_to_key[color_map[k]] = k
                self.replace_color_combo.configure(values=list(self._rep_color_label_to_key.keys()))
                self.replace_color_var.set(
                    color_map[self.replace_color_key] if self.replace_color_key in color_map else cur_c_lbl
                )
            self._update_replace_color_swatch()

        # Tablo hızlı filtreleri (Tip & Renk)
        flt_all = self._t("filter_all")
        short_styles = ANNOT_SHORT_LABELS[lang]
        self._flt_style_label_to_code: Dict[str, Optional[str]] = {flt_all: None}
        for c in STYLE_CODES:
            self._flt_style_label_to_code[short_styles[c]] = c
        self.filter_style_combo.configure(values=list(self._flt_style_label_to_code.keys()))
        self.filter_style_var.set(
            short_styles[self.filter_style_code] if self.filter_style_code in short_styles else flt_all
        )

        self._flt_color_label_to_key: Dict[str, Optional[str]] = {flt_all: None}
        for k in COLOR_KEYS + ["Diğer"]:
            self._flt_color_label_to_key[color_map[k]] = k
        self.filter_color_combo.configure(values=list(self._flt_color_label_to_key.keys()))
        self.filter_color_var.set(
            color_map[self.filter_color_key] if self.filter_color_key in color_map else flt_all
        )

    def _on_filter_changed(self, _event: object = None) -> None:
        self.filter_style_code = self._flt_style_label_to_code.get(self.filter_style_var.get())
        self.filter_color_key = self._flt_color_label_to_key.get(self.filter_color_var.get())
        self._populate_comment_tree()

    def _update_replace_color_swatch(self) -> None:
        if self.replace_color_key and self.replace_color_key in COLOR_HEX:
            bg = COLOR_HEX[self.replace_color_key]
        else:
            bg = self._selected_color_hex or "#FFFFFF"
        self.replace_color_swatch.configure(bg=bg)

    def _on_style_selected(self, _event: object = None) -> None:
        self.selected_style_code = self._style_label_to_code.get(
            self.style_var.get(), ANNOT_TYPE_HIGHLIGHT
        )
        self._save_settings_now()

    def _on_color_selected(self, _event: object = None) -> None:
        self.selected_color_key = self._color_label_to_key.get(self.color_var.get(), "Sarı")
        self.color_swatch.configure(bg=COLOR_HEX.get(self.selected_color_key, "#FFEB3B"))
        self._save_settings_now()

    def _update_match_mode_hint(self) -> None:
        if hasattr(self, "lbl_match_mode_hint"):
            hints = MATCH_MODE_HINTS.get(self.ui_lang, MATCH_MODE_HINTS["tr"])
            self.lbl_match_mode_hint.configure(
                text=hints.get(self.selected_match_mode, hints["prefix"])
            )

    def _on_match_mode_selected(self, _event: object = None) -> None:
        self.selected_match_mode = self._match_mode_label_to_code.get(
            self.match_mode_var.get(), "prefix"
        )
        self._update_match_mode_hint()
        self._save_settings_now()

    def _match_mode_flags(self) -> tuple:
        if self.selected_match_mode == "exact":
            return True, False
        if self.selected_match_mode == "substring":
            return False, False
        return True, True

    def _on_replace_style_selected(self, _event: object = None) -> None:
        self.replace_style_code = self._rep_style_label_to_code.get(self.replace_style_var.get())

    def _on_replace_color_selected(self, _event: object = None) -> None:
        self.replace_color_key = self._rep_color_label_to_key.get(self.replace_color_var.get())
        self._update_replace_color_swatch()

    # ---------------- Sözlük Dili Seçici & İndirici ----------------

    def _refresh_lang_combo(self) -> None:
        names = DICT_LANG_NAMES[self.ui_lang]
        dl_suf = self._t("lang_download_suffix")

        labels: List[str] = []
        self._lang_label_to_code: Dict[str, str] = {}
        selected_label = ""
        for code, fallback_name, _ in SUPPORTED_LANGUAGES:
            display_name = names.get(code, fallback_name)
            installed = is_language_installed(code)
            label = display_name if installed else f"{display_name} ({dl_suf})"
            labels.append(label)
            self._lang_label_to_code[label] = code
            if code == self.lang_code:
                selected_label = label

        self.lang_combo.configure(values=labels)
        if selected_label:
            self.lang_combo_var.set(selected_label)
        elif labels:
            self.lang_combo_var.set(labels[0])
            self.lang_code = SUPPORTED_LANGUAGES[0][0]
        self._update_lang_action_widget()

    def _update_lang_action_widget(self) -> None:
        self.lang_dl_btn.pack_forget()
        self.lang_status_lbl.pack_forget()
        if is_language_installed(self.lang_code):
            self.lang_status_lbl.configure(text=self._t("badge_installed"), foreground="#059669")
            self.lang_status_lbl.pack(side=tk.LEFT)
        else:
            self.lang_dl_btn.configure(text=self._t("btn_download_dict"), state="normal")
            self.lang_dl_btn.pack(side=tk.LEFT)

    def _on_lang_selected(self, _event: object = None) -> None:
        self.lang_code = self._lang_label_to_code.get(self.lang_combo_var.get(), "en")
        self._update_lang_action_widget()
        self._update_word_exists_hint()
        self._populate_comment_tree()
        self._save_settings_now()

    def _download_selected_lang(self) -> None:
        code = self.lang_code
        if is_language_installed(code):
            self._update_lang_action_widget()
            return
        self.lang_dl_btn.configure(text=self._t("btn_downloading"), state="disabled")
        self.lang_combo.configure(state="disabled")
        self.status_var.set(self._t("status_downloading"))

        def worker() -> None:
            try:
                count = download_language_dict(
                    code,
                    progress_cb=lambda m: self.after(0, lambda msg=m: self.status_var.set(msg)),
                )
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_lang_download_error(e))
                return
            self.after(0, lambda c=count: self._on_lang_download_done(code, c))

        threading.Thread(target=worker, daemon=True).start()

    def _on_lang_download_error(self, exc: Exception) -> None:
        self.lang_combo.configure(state="readonly")
        self._update_lang_action_widget()
        self.status_var.set(self._t("status_dl_err"))
        messagebox.showerror(self._t("err_dl_title"), self._t("err_dl_body", err=exc))

    def _on_lang_download_done(self, code: str, count: int) -> None:
        self.lang_combo.configure(state="readonly")
        self._refresh_lang_combo()
        self._update_word_exists_hint()
        self._populate_comment_tree()
        lang_name = DICT_LANG_NAMES[self.ui_lang].get(code, code)
        self.status_var.set(self._t("status_dl_done", lang=lang_name, count=f"{count:,}"))
        messagebox.showinfo(
            self._t("info_dl_done_title"),
            self._t("info_dl_done_body", lang=lang_name, count=f"{count:,}"),
        )

    # ---------------- Tablo Sıralama & Düzenleme ----------------

    def _update_selection_summary(self) -> None:
        sel = [i for i in self.comment_tree.selection() if i in self.comment_groups]
        if not sel:
            self.sel_summary_var.set(self._t("sel_summary_none"))
            self.lbl_sel_summary.configure(foreground="#6B7280")
            return
        sel_set = set(sel)
        total_comments = 0
        for iid in sel:
            # Üst düğüm de seçiliyse çift sayma
            anc = self.comment_tree.parent(iid)
            covered = False
            while anc:
                if anc in sel_set:
                    covered = True
                    break
                anc = self.comment_tree.parent(anc)
            if not covered:
                total_comments += self.comment_groups[iid]["count"]
        self.sel_summary_var.set(self._t("sel_summary", rows=len(sel), count=total_comments))
        self.lbl_sel_summary.configure(foreground="#059669")

    def _update_tree_heading_arrows(self) -> None:
        col_keys = {
            "word": ("#0", "col_word"),
            "pos": ("pos", "col_pos"),
            "comment": ("comment", "col_comment"),
            "style": ("style", "col_style"),
            "color": ("color", "col_color"),
            "count": ("count", "col_count"),
            "pages": ("pages", "col_pages"),
        }
        for col, (tree_col, key) in col_keys.items():
            title = self._t(key)
            if col == self._tree_sort_col:
                arrow = " ▼" if self._tree_sort_reverse else " ▲"
                self.comment_tree.heading(tree_col, text=title + arrow)
            else:
                self.comment_tree.heading(tree_col, text=title)

    def _sync_pos_column_visibility(self) -> None:
        if not hasattr(self, "comment_tree"):
            return
        if self.show_pos_col_var.get():
            self.comment_tree.configure(
                displaycolumns=("pos", "comment", "style", "color", "count", "pages")
            )
        else:
            self.comment_tree.configure(
                displaycolumns=("comment", "style", "color", "count", "pages")
            )
            if self._tree_sort_col == "pos":
                self._tree_sort_col = "word"
                self._tree_sort_reverse = False
                self._update_tree_heading_arrows()
                self._populate_comment_tree()

    def _on_show_pos_col_toggled(self) -> None:
        self._sync_pos_column_visibility()
        self._save_settings_now()

    def _sort_comment_tree(self, col: str) -> None:
        if self._tree_sort_col == col:
            self._tree_sort_reverse = not self._tree_sort_reverse
        else:
            self._tree_sort_col = col
            self._tree_sort_reverse = col == "count"
        self._update_tree_heading_arrows()
        self._sync_pos_column_visibility()
        self._populate_comment_tree()

    def _format_word_pos_label(self, word: str) -> str:
        clean = _strip_punct(" ".join((word or "").split())) or (word or "").strip()
        pos_code = lookup_word_pos(clean, self.lang_code) if clean else None
        return f"({localize_pos(pos_code or '?', self.ui_lang)})"

    def _tree_sort_key(self, g: dict) -> tuple:
        col = self._tree_sort_col
        word_k = (_EDGE_PUNCT_RE.sub("", g["word"]) or g["word"]).lower()
        pos_k = (g.get("pos_label") or "").lower()
        comm_k = g["comment"].lower()
        style_k = ANNOT_SHORT_LABELS[self.ui_lang].get(g["style"], g["style"]).lower()
        color_k = COLOR_LABELS[self.ui_lang].get(g["color_name"], g["color_name"]).lower()
        first_page = min(g["pages"]) if g["pages"] else 0
        if col == "pos":
            return (pos_k, word_k, comm_k)
        if col == "comment":
            return (comm_k, word_k)
        if col == "style":
            return (style_k, word_k, comm_k)
        if col == "color":
            return (color_k, word_k, comm_k)
        if col == "count":
            return (g["count"], word_k, comm_k)
        if col == "pages":
            return (first_page, word_k, comm_k)
        return (word_k, comm_k, style_k, color_k)

    def _schedule_tree_filter(self) -> None:
        if self._filter_job is not None:
            try:
                self.after_cancel(self._filter_job)
            except tk.TclError:
                pass
        self._filter_job = self.after(100, self._run_tree_filter)

    def _run_tree_filter(self) -> None:
        self._filter_job = None
        self._populate_comment_tree()

    def _insert_occurrences(
        self,
        parent_iid: str,
        v: dict,
        pos_label: str,
        style_label: str,
        color_label: str,
    ) -> None:
        page_pref = self._t("page_prefix")
        comm_line = v["comment"].replace("\n", " ")
        ordered_occs = sorted(
            v["occurrences"],
            key=lambda o: (
                o.page_number,
                o.rect[1] if o.rect else 0.0,
                o.rect[0] if o.rect else 0.0,
            ),
        )
        page_totals: Dict[int, int] = {}
        for o in ordered_occs:
            page_totals[o.page_number] = page_totals.get(o.page_number, 0) + 1
        page_seen: Dict[int, int] = {}
        for occ in ordered_occs:
            page_seen[occ.page_number] = page_seen.get(occ.page_number, 0) + 1
            idx_on_page = page_seen[occ.page_number]
            page_lbl = (
                f"{page_pref}{occ.page_number} (#{idx_on_page})"
                if page_totals[occ.page_number] > 1
                else f"{page_pref}{occ.page_number}"
            )
            raw_shown = (
                " ".join((occ.raw_word_text or occ.word_text or "").split())
                or self._t("sticky_placeholder")
            )
            child_iid = self.comment_tree.insert(
                parent_iid,
                tk.END,
                text=raw_shown,
                values=(pos_label, comm_line, style_label, color_label, 1, page_lbl),
            )
            self.comment_groups[child_iid] = {
                "word": v["word"],
                "raw_word": raw_shown,
                "comment": v["comment"],
                "style": v["style"],
                "color_name": v["color_name"],
                "color_hex": COLOR_HEX.get(v["color_name"]) or _rgb_to_hex(occ.color),
                "count": 1,
                "mode": "single",
                "page_index": occ.page_index,
                "page_label": page_lbl,
                "rect": list(occ.rect) if occ.rect else None,
            }

    def _ensure_children_loaded(self, parent_iid: str) -> None:
        payload = self._lazy_children.pop(parent_iid, None)
        if not payload or not self.comment_tree.exists(parent_iid):
            return
        for dummy in self.comment_tree.get_children(parent_iid):
            self.comment_tree.delete(dummy)
        v, pos_label, style_label, color_label = payload
        self._insert_occurrences(parent_iid, v, pos_label, style_label, color_label)

    def _on_tree_open(self, _event: object = None) -> None:
        to_load = [
            iid
            for iid in list(self._lazy_children)
            if self.comment_tree.exists(iid) and self.comment_tree.item(iid, "open")
        ]
        focus_iid = self.comment_tree.focus()
        if focus_iid and focus_iid in self._lazy_children and focus_iid not in to_load:
            to_load.append(focus_iid)
        for iid in to_load:
            self._ensure_children_loaded(iid)

    def _populate_comment_tree(self) -> None:
        if self._filter_job is not None:
            try:
                self.after_cancel(self._filter_job)
            except tk.TclError:
                pass
            self._filter_job = None
        self.comment_tree.delete(*self.comment_tree.get_children())
        self.comment_groups = {}
        self._lazy_children = {}

        # 1. Aşama: Tam yazılış (büyük/küçük harf ve tire duyarlı) + kaynak aranan kelime + yorum + tip + renk
        variant_map: Dict[tuple, dict] = {}
        for c in self.existing_comments:
            norm_word = " ".join((c.word_text or "").split())
            raw_word = " ".join((c.raw_word_text or c.word_text or "").split())
            src_term = (c.source_term or "").strip()
            comment = c.comment_text.strip()
            style_code = (c.annot_type or "highlight").strip().lower()
            color_name = color_name_from_rgb(c.color)
            vkey = (src_term, raw_word, comment, style_code, color_name)
            v = variant_map.setdefault(
                vkey,
                {
                    "word": norm_word,
                    "raw_word": raw_word,
                    "source_term": src_term,
                    "comment": comment,
                    "style": style_code,
                    "color_name": color_name,
                    "color_hex": COLOR_HEX.get(color_name) or _rgb_to_hex(c.color),
                    "count": 0,
                    "pages": set(),
                    "occurrences": [],
                },
            )
            v["count"] += 1
            v["pages"].add(c.page_number)
            v["occurrences"].append(c)

        # 2. Aşama: Ana grup birleştirme
        # - Aranan kelime (source_term) kayıtlıysa, ana başlık BİREBİR kullanıcının yazdığı kelime olur.
        # - Eski/etiketsiz yorumlar aynı kök + temel yorumlu bir source_term grubuna uyuyorsa onunla birleşir.
        super_map: Dict[tuple, dict] = {}
        pfx_to_src_key: Dict[tuple, tuple] = {}

        all_variants = list(variant_map.values())
        # Önce source_term etiketli yorumları yerleştir
        for v in all_variants:
            if not v["source_term"]:
                continue
            base_comm, _pos = _split_pos_suffix(v["comment"])
            skey = ("src", v["source_term"], base_comm.lower(), v["style"], v["color_name"])
            sg = super_map.setdefault(
                skey,
                {
                    "source_term": v["source_term"],
                    "base_comment": base_comm,
                    "style": v["style"],
                    "color_name": v["color_name"],
                    "variants": [],
                    "count": 0,
                    "pages": set(),
                },
            )
            sg["variants"].append(v)
            sg["count"] += v["count"]
            sg["pages"].update(v["pages"])
            src_pref = _word_root_prefix(v["source_term"])
            pfx_key = (
                src_pref if len(src_pref) >= 3 else v["source_term"].lower(),
                base_comm.lower(),
                v["style"],
                v["color_name"],
            )
            pfx_to_src_key.setdefault(pfx_key, skey)

        # Sonra etiketsiz (eski) yorumları yerleştir
        for v in all_variants:
            if v["source_term"]:
                continue
            base_comm, _pos = _split_pos_suffix(v["comment"])
            pref3 = _word_root_prefix(v["word"])
            pfx_key = (
                pref3 if len(pref3) >= 3 else v["word"].lower(),
                base_comm.lower(),
                v["style"],
                v["color_name"],
            )
            skey = pfx_to_src_key.get(pfx_key, ("pfx",) + pfx_key)
            sg = super_map.setdefault(
                skey,
                {
                    "source_term": "",
                    "base_comment": base_comm,
                    "style": v["style"],
                    "color_name": v["color_name"],
                    "variants": [],
                    "count": 0,
                    "pages": set(),
                },
            )
            # Aynı raw_word + comment zaten bu grupta varsa birleştir
            merged = False
            for ex in sg["variants"]:
                if ex["raw_word"] == v["raw_word"] and ex["comment"] == v["comment"]:
                    ex["count"] += v["count"]
                    ex["pages"].update(v["pages"])
                    ex["occurrences"].extend(v["occurrences"])
                    merged = True
                    break
            if not merged:
                sg["variants"].append(v)
            sg["count"] += v["count"]
            sg["pages"].update(v["pages"])

        # Her ana grup için başlık seç: source_term varsa BİREBİR o, yoksa en temiz/kısa yazılış
        super_list: List[dict] = []
        for sg in super_map.values():
            src_title = sg.get("source_term") or ""

            def _pick_key(v: dict) -> tuple:
                rw = v["raw_word"]
                exact_src = 0 if (src_title and rw == src_title) else 1
                clean = _EDGE_PUNCT_RE.sub("", rw)
                has_noise = 0 if (rw == clean and clean and "-" not in rw and " " not in rw) else 1
                is_upper = 0 if rw == rw.lower() else 1
                has_pos = 1 if _split_pos_suffix(v["comment"])[1] else 0
                return (exact_src, has_pos, has_noise, len(rw), is_upper, -v["count"], rw.lower(), rw)

            sg["variants"].sort(key=_pick_key)
            sg["word"] = src_title or sg["variants"][0]["raw_word"] or sg["variants"][0]["word"]
            sg["pos_label"] = self._format_word_pos_label(sg["word"])
            sg["comment"] = sg["base_comment"]
            super_list.append(sg)
        self._unique_group_count = len(super_list)

        short_styles = ANNOT_SHORT_LABELS[self.ui_lang]
        color_map = COLOR_LABELS[self.ui_lang]
        filt = (self.tree_filter_var.get() or "").strip().lower()
        flt_style = self.filter_style_code
        flt_color = self.filter_color_key

        def _attach_lazy_occurrences(
            parent_iid: str, v: dict, pos_label: str, style_label: str, color_label: str
        ) -> None:
            if not v["occurrences"]:
                return
            # 3. seviye tekil sayfaları yalnızca satır açıldığında yükle (4500+ satırda anında tepki!)
            self._lazy_children[parent_iid] = (v, pos_label, style_label, color_label)
            self.comment_tree.insert(parent_iid, tk.END, text="")

        self._visible_export_rows = []
        for sg in sorted(super_list, key=self._tree_sort_key, reverse=self._tree_sort_reverse):
            if flt_style and sg["style"] != flt_style:
                continue
            if flt_color and sg["color_name"] != flt_color:
                continue
            if filt:
                any_hit = (
                    filt in sg["word"].lower()
                    or filt in sg["comment"].lower()
                    or filt in sg["pos_label"].lower()
                    or any(
                        filt in v["raw_word"].lower()
                        or filt in v["word"].lower()
                        or filt in v["comment"].lower()
                        for v in sg["variants"]
                    )
                )
                if not any_hit:
                    continue

            pages = sorted(sg["pages"])
            pages_txt = ", ".join(str(p) for p in pages[:8]) + (" ..." if len(pages) > 8 else "")
            all_pages_txt = ", ".join(str(p) for p in pages)
            shown_word = sg["word"] or self._t("sticky_placeholder")
            sg_pos_label = sg["pos_label"]
            style_label = short_styles.get(sg["style"], sg["style"].title())
            color_label = color_map.get(sg["color_name"], sg["color_name"])
            self._visible_export_rows.append(
                {
                    "word": sg["word"],
                    "comment": sg["comment"],
                    "style": sg["style"],
                    "color_name": sg["color_name"],
                    "count": sg["count"],
                    "pages_txt": all_pages_txt,
                }
            )

            # Tek varyant ve yazılışı ana başlıkla birebir aynıysa 2 seviye;
            # birden fazla varyant varsa VEYA bulunan yazılış aranan kelimeden farklıysa 3 seviye göster
            if len(sg["variants"]) == 1 and (sg["variants"][0]["raw_word"] or "") == sg["word"]:
                v = sg["variants"][0]
                v_pos_label = self._format_word_pos_label(v["word"] or v["raw_word"])
                comm_line = v["comment"].replace("\n", " ")
                iid = self.comment_tree.insert(
                    "",
                    tk.END,
                    text=shown_word,
                    values=(v_pos_label, comm_line, style_label, color_label, v["count"], pages_txt),
                )
                self.comment_groups[iid] = {
                    "word": v["word"],
                    "raw_word": v["raw_word"],
                    "comment": v["comment"],
                    "style": v["style"],
                    "color_name": v["color_name"],
                    "color_hex": v["color_hex"],
                    "count": v["count"],
                    "mode": "variant",
                    "occurrences": v["occurrences"],
                }
                _attach_lazy_occurrences(iid, v, v_pos_label, style_label, color_label)
            else:
                # 3 seviyeli ağaç: Aranan Kelime (Ana Başlık) -> Bulunan Yazılışlar -> Tekil Sayfalar
                comm_line = sg["comment"].replace("\n", " ")
                super_iid = self.comment_tree.insert(
                    "",
                    tk.END,
                    text=shown_word,
                    values=(sg_pos_label, comm_line, style_label, color_label, sg["count"], pages_txt),
                )
                self.comment_groups[super_iid] = {
                    "word": sg["word"],
                    "comment": sg["comment"],
                    "style": sg["style"],
                    "color_name": sg["color_name"],
                    "color_hex": sg["variants"][0]["color_hex"],
                    "count": sg["count"],
                    "mode": "super",
                    "variants": sg["variants"],
                }
                for v in sg["variants"]:
                    v_pages = sorted(v["pages"])
                    v_pages_txt = ", ".join(str(p) for p in v_pages[:8]) + (" ..." if len(v_pages) > 8 else "")
                    v_shown = v["raw_word"] or self._t("sticky_placeholder")
                    v_pos_label = self._format_word_pos_label(v["word"] or v["raw_word"])
                    v_comm_line = v["comment"].replace("\n", " ")
                    v_iid = self.comment_tree.insert(
                        super_iid,
                        tk.END,
                        text=v_shown,
                        values=(v_pos_label, v_comm_line, style_label, color_label, v["count"], v_pages_txt),
                    )
                    self.comment_groups[v_iid] = {
                        "word": v["word"],
                        "raw_word": v["raw_word"],
                        "comment": v["comment"],
                        "style": v["style"],
                        "color_name": v["color_name"],
                        "color_hex": v["color_hex"],
                        "count": v["count"],
                        "mode": "variant",
                        "occurrences": v["occurrences"],
                    }
                    _attach_lazy_occurrences(v_iid, v, v_pos_label, style_label, color_label)

        self._has_tree_selection = False
        self._selected_current_style = None
        self._selected_current_color = None
        self._selected_color_hex = "#FFFFFF"
        self.replace_style_code = None
        self.replace_color_key = None
        self.new_comment_var.set("")
        self._refresh_style_and_color_combos()
        self._update_selection_summary()
        self._clear_context_preview()

        # Düzenleme sonrası aynı satırı yeniden seç (yeni renk/tip anında '(Mevcut)' olarak görünür)
        if self._reselect_target:
            t_word, t_comm, t_style, t_color = self._reselect_target
            self._reselect_target = None
            match_iid: Optional[str] = None
            for iid, g in self.comment_groups.items():
                if g.get("mode") == "single":
                    continue
                if (
                    (g.get("word") or "").lower() == t_word
                    and g.get("comment", "").strip().lower() == t_comm
                    and (not t_style or g.get("style") == t_style)
                    and (not t_color or g.get("color_name") == t_color)
                ):
                    match_iid = iid
                    break
            if not match_iid:
                for iid, g in self.comment_groups.items():
                    if g.get("mode") != "single" and (g.get("word") or "").lower() == t_word:
                        match_iid = iid
                        break
            if match_iid:
                parent_iid = self.comment_tree.parent(match_iid)
                if parent_iid:
                    self.comment_tree.item(parent_iid, open=True)
                self.comment_tree.selection_set(match_iid)
                self.comment_tree.see(match_iid)
                self._on_tree_select()

    def _on_tree_select(self, _event: object = None) -> None:
        sel = [i for i in self.comment_tree.selection() if i in self.comment_groups]
        self._has_tree_selection = bool(sel)
        styles = {self.comment_groups[i].get("style") for i in sel}
        colors = {self.comment_groups[i].get("color_name") for i in sel}
        hexes = {self.comment_groups[i].get("color_hex", "#FFFFFF") for i in sel}
        self._selected_current_style = next(iter(styles)) if len(styles) == 1 else None
        self._selected_current_color = next(iter(colors)) if len(colors) == 1 else None
        self._selected_color_hex = next(iter(hexes)) if len(hexes) == 1 else "#FFFFFF"
        if len(sel) == 1:
            self.new_comment_var.set(self.comment_groups[sel[0]]["comment"].replace("\n", " "))
        elif not sel:
            self.new_comment_var.set("")
        self.replace_style_code = None
        self.replace_color_key = None
        self._refresh_style_and_color_combos()
        self._update_selection_summary()
        if not self._syncing_ctx_select:
            self._load_context_for_selection(sel)

    # ---------------- Cümle Bağlamı Önizleme (Anlık / Tek Sayfa) ----------------

    def _clear_context_preview(self) -> None:
        self._ctx_occurrences = []
        self._ctx_pos = 0
        self._ctx_req_id += 1
        self.ctx_idx_var.set("")
        self.btn_ctx_prev.configure(state="disabled")
        self.btn_ctx_next.configure(state="disabled")
        self.ctx_text.configure(state="normal")
        self.ctx_text.delete("1.0", tk.END)
        self.ctx_text.insert("1.0", self._t("ctx_placeholder"), "muted")
        self.ctx_text.configure(state="disabled")

    def _load_context_for_selection(self, sel_iids: List[str]) -> None:
        if not sel_iids:
            self._clear_context_preview()
            return
        sel_iid = sel_iids[0]
        g = self.comment_groups[sel_iid]
        page_pref = self._t("page_prefix")
        occs: List[tuple] = []
        start_pos = 0

        if g.get("mode") == "single":
            # 3. seviye tekil satır seçildiyse: aynı üst başlık altındaki tüm kardeş geçişleri yükle,
            # böylece ◀ / ▶ okları tüm sayfalarda aktif olarak gezer ve ağaç seçimini de kaydırır!
            parent_iid = self.comment_tree.parent(sel_iid)
            sib_iids = list(self.comment_tree.get_children(parent_iid)) if parent_iid else [sel_iid]
            for s_iid in sib_iids:
                sg_item = self.comment_groups.get(s_iid)
                if not sg_item:
                    continue
                if s_iid == sel_iid:
                    start_pos = len(occs)
                occs.append(
                    (
                        sg_item.get("page_index", 0),
                        sg_item.get("page_label") or f"{page_pref}{sg_item.get('page_index', 0) + 1}",
                        tuple(sg_item["rect"]) if sg_item.get("rect") else None,
                        sg_item.get("raw_word") or sg_item.get("word") or "",
                        s_iid,
                    )
                )
        else:
            raw_list: List[ExistingComment] = []
            if g.get("mode") == "super":
                for v in g.get("variants", []):
                    raw_list.extend(v.get("occurrences", []))
            else:
                raw_list.extend(g.get("occurrences", []))
            raw_list.sort(
                key=lambda o: (
                    o.page_number,
                    o.rect[1] if o.rect else 0.0,
                    o.rect[0] if o.rect else 0.0,
                )
            )
            page_totals: Dict[int, int] = {}
            for o in raw_list:
                page_totals[o.page_number] = page_totals.get(o.page_number, 0) + 1
            page_seen: Dict[int, int] = {}
            for o in raw_list:
                page_seen[o.page_number] = page_seen.get(o.page_number, 0) + 1
                p_lbl = (
                    f"{page_pref}{o.page_number} (#{page_seen[o.page_number]})"
                    if page_totals[o.page_number] > 1
                    else f"{page_pref}{o.page_number}"
                )
                occs.append((o.page_index, p_lbl, o.rect, o.raw_word_text or o.word_text, None))

        if not occs:
            self._clear_context_preview()
            return
        self._ctx_occurrences = occs
        self._ctx_pos = start_pos
        self._render_current_context()

    def _step_context(self, delta: int) -> None:
        if len(self._ctx_occurrences) <= 1:
            return
        self._ctx_pos = (self._ctx_pos + delta) % len(self._ctx_occurrences)
        target_iid = self._ctx_occurrences[self._ctx_pos][4]
        if target_iid and self.comment_tree.exists(target_iid):
            self._syncing_ctx_select = True
            try:
                self.comment_tree.selection_set(target_iid)
                self.comment_tree.see(target_iid)
                self._on_tree_select()
            finally:
                self._syncing_ctx_select = False
        self._render_current_context()

    def _render_current_context(self) -> None:
        n = len(self._ctx_occurrences)
        if n == 0:
            self._clear_context_preview()
            return
        nav_state = "normal" if n > 1 else "disabled"
        self.btn_ctx_prev.configure(state=nav_state)
        self.btn_ctx_next.configure(state=nav_state)
        self.ctx_idx_var.set(f"{self._ctx_pos + 1}/{n}")

        page_idx, page_lbl, rect, word_hint, _iid = self._ctx_occurrences[self._ctx_pos]
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            self._display_context_result(page_lbl, "", word_hint, "")
            return
        pending_entry = self.pending_saves.get(os.path.abspath(pdf_path))
        read_path = pending_entry.get("tmp") if pending_entry else pdf_path
        if not read_path or not os.path.isfile(read_path):
            read_path = pdf_path

        self._ctx_req_id += 1
        req_id = self._ctx_req_id

        def worker() -> None:
            try:
                src = read_path if os.path.isfile(read_path) else pdf_path
                before, hit, after = extract_context_snippet(src, page_idx, rect, word_hint)
            except Exception:
                before, hit, after = "", "", ""
            self.after(0, lambda: self._on_context_loaded(req_id, page_lbl, before, hit, after))

        threading.Thread(target=worker, daemon=True).start()

    def _on_context_loaded(self, req_id: int, page_lbl: str, before: str, hit: str, after: str) -> None:
        if req_id != self._ctx_req_id:
            return
        self._display_context_result(page_lbl, before, hit, after)

    def _display_context_result(self, page_lbl: str, before: str, hit: str, after: str) -> None:
        self.ctx_text.configure(state="normal")
        self.ctx_text.delete("1.0", tk.END)
        if not before and not hit and not after:
            self.ctx_text.insert("1.0", f"{page_lbl}: {self._t('ctx_not_found')}", "muted")
        else:
            self.ctx_text.insert(tk.END, f"{page_lbl}: ", "meta")
            if before:
                self.ctx_text.insert(tk.END, before + " ")
            if hit:
                self.ctx_text.insert(tk.END, hit, "hit")
            if after:
                self.ctx_text.insert(tk.END, " " + after)
        self.ctx_text.configure(state="disabled")

    # ---------------- Dışa Aktar (Excel CSV / Anki) & Toplu İçe Aktar ----------------

    def _export_comments(self) -> None:
        rows = self._visible_export_rows
        if not rows:
            messagebox.showinfo(self._t("res_title"), self._t("export_empty"))
            return
        pdf_path = self.pdf_path_var.get().strip()
        stem = Path(pdf_path).stem if pdf_path else "kelimeler"
        initial_dir = str(Path(pdf_path).parent) if pdf_path else self.settings.get("last_dir")
        out_path = filedialog.asksaveasfilename(
            title=self._t("dlg_export_title"),
            initialdir=initial_dir if initial_dir and os.path.isdir(initial_dir) else None,
            initialfile=f"{stem}_kelimeler.csv",
            defaultextension=".csv",
            filetypes=[
                (self._t("ft_csv_excel"), "*.csv"),
                (self._t("ft_anki_txt"), "*.txt"),
            ],
        )
        if not out_path:
            return
        try:
            if out_path.lower().endswith(".txt"):
                cnt = export_vocab_anki(out_path, rows)
            else:
                cnt = export_vocab_csv(out_path, rows, ui_lang=self.ui_lang)
        except Exception as exc:
            messagebox.showerror(self._t("err_title"), self._t("err_apply_body", err=exc))
            return
        msg = self._t("export_done", count=cnt, path=out_path)
        self.status_var.set(msg.replace("\n", " "))
        messagebox.showinfo(self._t("info_done_title"), msg)

    def _open_batch_import_dialog(self) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            messagebox.showwarning(self._t("warn_missing"), self._t("warn_no_pdf"))
            return

        dlg = tk.Toplevel(self)
        dlg.title(self._t("dlg_batch_title"))
        dlg.configure(bg="#F5F7FA")
        dlg.transient(self)
        dlg.grab_set()
        dw, dh = 620, 440
        px = self.winfo_rootx() + max(0, (self.winfo_width() - dw) // 2)
        py = self.winfo_rooty() + max(0, (self.winfo_height() - dh) // 2)
        dlg.geometry(f"{dw}x{dh}+{px}+{py}")
        dlg.minsize(480, 340)

        body = ttk.Frame(dlg, padding=12)
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)

        top_row = ttk.Frame(body)
        top_row.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        top_row.columnconfigure(1, weight=1)

        count_var = tk.StringVar(value=self._t("batch_ready_count", count=0))
        keep_csv_style_var = tk.BooleanVar(value=True)

        def _refresh_count(_event: object = None) -> None:
            parsed = parse_vocab_text(txt.get("1.0", tk.END))
            count_var.set(self._t("batch_ready_count", count=len(parsed)))

        def _pick_file() -> None:
            initial = self.settings.get("last_dir")
            fpath = filedialog.askopenfilename(
                parent=dlg,
                title=self._t("btn_load_vocab_file"),
                initialdir=initial if initial and os.path.isdir(initial) else None,
                filetypes=[
                    (self._t("ft_vocab_files"), "*.csv;*.txt"),
                    (self._t("ft_all"), "*.*"),
                ],
            )
            if not fpath:
                return
            try:
                raw_text, _ = parse_vocab_file(fpath)
            except Exception as exc:
                messagebox.showerror(self._t("err_title"), str(exc), parent=dlg)
                return
            txt.delete("1.0", tk.END)
            txt.insert("1.0", raw_text)
            _refresh_count()

        ttk.Button(top_row, text=self._t("btn_load_vocab_file"), command=_pick_file).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            top_row,
            textvariable=count_var,
            style="Bg.TLabel",
            foreground="#059669",
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=1, sticky="e")

        ttk.Label(body, text=self._t("batch_hint"), style="Bg.TLabel", wraplength=580).grid(
            row=1, column=0, sticky="w", pady=(0, 6)
        )

        txt_wrap = tk.Frame(body, bg="#FFFFFF")
        txt_wrap.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
        txt_wrap.columnconfigure(0, weight=1)
        txt_wrap.rowconfigure(0, weight=1)

        txt = tk.Text(
            txt_wrap,
            font=("Consolas", 9),
            wrap=tk.NONE,
            relief=tk.SOLID,
            borderwidth=1,
            padx=6,
            pady=4,
        )
        txt.grid(row=0, column=0, sticky="nsew")
        sy = ttk.Scrollbar(txt_wrap, orient=tk.VERTICAL, command=txt.yview)
        sy.grid(row=0, column=1, sticky="ns")
        sx = ttk.Scrollbar(txt_wrap, orient=tk.HORIZONTAL, command=txt.xview)
        sx.grid(row=1, column=0, sticky="ew")
        txt.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        txt.bind("<KeyRelease>", _refresh_count)

        tk.Checkbutton(
            body,
            text=self._t("chk_keep_csv_style"),
            variable=keep_csv_style_var,
            bg="#F5F7FA",
            activebackground="#F5F7FA",
            font=("Segoe UI", 8),
            anchor="w",
        ).grid(row=3, column=0, sticky="ew", pady=(0, 8))

        btn_row = ttk.Frame(body)
        btn_row.grid(row=4, column=0, sticky="e")

        def _submit() -> None:
            entries = parse_vocab_text(txt.get("1.0", tk.END))
            if not entries:
                messagebox.showwarning(self._t("warn_missing"), self._t("batch_empty_warn"), parent=dlg)
                return
            use_csv_style = keep_csv_style_var.get()
            dlg.destroy()
            self._run_batch_import(entries, use_csv_style)

        ttk.Button(btn_row, text=self._t("btn_cancel"), command=dlg.destroy).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            btn_row,
            text=self._t("btn_batch_apply"),
            style="Primary.TButton",
            command=_submit,
        ).pack(side=tk.LEFT)

    def _run_batch_import(self, entries: List[dict], use_entry_styles: bool) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            messagebox.showwarning(self._t("warn_missing"), self._t("warn_no_pdf"))
            return
        page_range = self.page_range_var.get().strip()
        if page_range:
            try:
                parse_page_range(page_range, 10**6)
            except ValueError:
                messagebox.showwarning(self._t("warn_missing"), self._t("warn_bad_page_range"))
                return
        include_family = self.word_family_var.get()
        family_lang = self.lang_code
        if include_family and not is_language_installed(family_lang):
            messagebox.showinfo(self._t("info_dict_missing_title"), self._t("info_dict_missing_add"))
            return

        abs_target = os.path.abspath(pdf_path)
        pending_entry = self.pending_saves.get(abs_target)
        source_pdf = pending_entry.get("tmp") if pending_entry else pdf_path
        if not source_pdf or not os.path.isfile(source_pdf):
            source_pdf = pdf_path

        style_code = self.selected_style_code
        color_rgb = COMMENT_COLORS.get(self.selected_color_key, COMMENT_COLORS["Sarı"])
        author = self.author_var.get().strip()
        case_sensitive = self.case_sensitive_var.get()
        whole_word, prefix_match = self._match_mode_flags()
        pos_tag_lang = self.ui_lang
        prev_ops_copy = list(pending_entry.get("ops", [])) if pending_entry else []

        op = {
            "kind": "batch_add",
            "entries": entries,
            "style": style_code,
            "color": list(color_rgb),
            "author": author,
            "case_sensitive": case_sensitive,
            "whole_word": whole_word,
            "prefix_match": prefix_match,
            "include_word_family": include_family,
            "word_family_lang": family_lang,
            "pos_tag_lang": pos_tag_lang,
            "page_range": page_range,
            "use_entry_styles": use_entry_styles,
        }
        self._set_busy(True, self._t("status_batch_adding", count=len(entries)))

        def worker() -> None:
            snap_path: Optional[str] = None
            try:
                actual_src = source_pdf if os.path.isfile(source_pdf) else pdf_path
                snap_path = self._create_undo_snapshot(actual_src)
                summary = apply_batch_comments_to_pdf(
                    input_pdf=actual_src,
                    output_pdf=pdf_path,
                    entries=entries,
                    default_style=style_code,
                    default_color_rgb=color_rgb,
                    author=author,
                    case_sensitive=case_sensitive,
                    whole_word=whole_word,
                    prefix_match=prefix_match,
                    include_word_family=include_family,
                    word_family_lang=family_lang,
                    pos_tag_lang=pos_tag_lang,
                    page_range=page_range,
                    use_entry_styles=use_entry_styles,
                    skip_duplicates=True,
                    defer_if_locked=True,
                    progress_cb=lambda p: self.after(0, lambda v=p: self._set_progress(v)),
                )
            except Exception as exc:
                self._discard_file(snap_path)
                self.after(0, lambda e=exc: self._on_apply_error(e))
                return
            self.after(
                0,
                lambda: self._on_apply_done(
                    pdf_path, f"{len(entries)} kelime", summary, op, snap_path, prev_ops_copy
                ),
            )

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- PDF Seçimi & Tarama ----------------

    def _select_pdf(self) -> None:
        initial = self.settings.get("last_dir")
        path = filedialog.askopenfilename(
            title=self._t("dlg_select_pdf"),
            initialdir=initial if initial and os.path.isdir(initial) else None,
            filetypes=[(self._t("ft_pdf"), "*.pdf"), (self._t("ft_all"), "*.*")],
        )
        if not path:
            return
        self.settings["last_dir"] = str(Path(path).parent)
        self._save_settings_now()
        self._scanned_pdf_path = None
        self._dirty_scan_pages.clear()
        self.pdf_path_var.set(path)
        self._update_undo_btn()
        self._scan_current_pdf(show_progress=True)

    def _scan_current_pdf(
        self,
        show_progress: bool = True,
        only_pages: Optional[List[int]] = None,
    ) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            return
        abs_target = os.path.abspath(pdf_path)
        pending_entry = self.pending_saves.get(abs_target)
        scan_path = pending_entry.get("tmp") if pending_entry else pdf_path
        if not scan_path or not os.path.isfile(scan_path):
            scan_path = pdf_path

        partial_pages: Optional[List[int]] = None
        if only_pages and self._scanned_pdf_path == abs_target:
            self._dirty_scan_pages.update(p for p in only_pages if p >= 0)
            if len(self._dirty_scan_pages) <= 150:
                partial_pages = sorted(self._dirty_scan_pages)
            else:
                self._dirty_scan_pages.clear()
        else:
            self._dirty_scan_pages.clear()

        self.btn_refresh_list.configure(state="disabled")
        loading_msg = self._t("status_loading_pdf")
        if show_progress:
            self.status_var.set(loading_msg)
            self._set_progress(0)
            self.configure(cursor="watch")

        cb = (lambda p: self.after(0, lambda v=p: self._set_progress(v))) if show_progress else None
        self._scan_gen += 1
        my_gen = self._scan_gen
        cancel_fn = lambda g=my_gen: g != self._scan_gen

        def worker() -> None:
            page_cnt = 0
            try:
                try:
                    page_cnt = get_pdf_page_count(scan_path)
                    comments = scan_existing_comments(
                        scan_path,
                        progress_cb=cb,
                        pages=partial_pages,
                        cancel_check=cancel_fn,
                    )
                except Exception:
                    # Bekleyen geçici dosya tam bu anda asıl PDF'in üzerine taşınmış olabilir
                    if scan_path != pdf_path and os.path.isfile(pdf_path):
                        page_cnt = get_pdf_page_count(pdf_path)
                        comments = scan_existing_comments(
                            pdf_path,
                            progress_cb=cb,
                            pages=partial_pages,
                            cancel_check=cancel_fn,
                        )
                    else:
                        raise
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_scan_error(e, my_gen))
                return
            if cancel_fn():
                return
            self.after(
                0,
                lambda c=comments, pc=page_cnt: self._on_scan_done(
                    c, show_progress, my_gen, abs_target, partial_pages, pc
                ),
            )

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_error(self, exc: Exception, gen: Optional[int] = None) -> None:
        if gen is not None and gen != self._scan_gen:
            return
        self.btn_refresh_list.configure(state="normal")
        self.configure(cursor="")
        self._set_progress(0)
        self._scanned_pdf_path = None
        self._dirty_scan_pages.clear()
        self.existing_comments = []
        self.status_var.set(self._t("existing_err", err=exc))
        self._populate_comment_tree()

    def _on_word_var_change(self) -> None:
        self._refresh_placeholders()
        self._update_word_exists_hint()

    def _on_comment_focus_in(self, _event: object = None) -> None:
        self.comment_border.configure(highlightbackground="#2563EB")
        self._refresh_placeholders()

    def _on_comment_focus_out(self, _event: object = None) -> None:
        self.comment_border.configure(highlightbackground="#CBD5E1")
        self._refresh_placeholders()

    def _refresh_placeholders(self) -> None:
        try:
            focused = self.focus_get()
        except KeyError:
            focused = None
        if focused != self.word_entry and not self.word_var.get():
            self._lbl_word_ph.place(relx=0.0, rely=0.5, anchor="w", x=6)
        else:
            self._lbl_word_ph.place_forget()

        has_comment = bool(self.comment_text.get("1.0", "end-1c").strip())
        if focused != self.comment_text and not has_comment:
            self._lbl_comment_ph.place(x=8, y=5, anchor="nw")
        else:
            self._lbl_comment_ph.place_forget()

    def _on_scan_done(
        self,
        comments: List[ExistingComment],
        show_progress: bool = True,
        gen: Optional[int] = None,
        scanned_path: Optional[str] = None,
        partial_pages: Optional[List[int]] = None,
        page_count: Optional[int] = None,
    ) -> None:
        if gen is not None and gen != self._scan_gen:
            return
        self.btn_refresh_list.configure(state="normal")
        self.configure(cursor="")
        self._dirty_scan_pages.clear()
        if page_count is not None and page_count > 0:
            self._pdf_page_count = page_count
        if partial_pages is not None:
            affected_set = set(partial_pages)
            kept = [c for c in self.existing_comments if c.page_index not in affected_set]
            merged = kept + comments
            merged.sort(
                key=lambda c: (
                    c.page_index,
                    c.rect[1] if c.rect else 0.0,
                    c.rect[0] if c.rect else 0.0,
                )
            )
            self.existing_comments = merged
        else:
            self.existing_comments = comments
            if scanned_path:
                self._scanned_pdf_path = scanned_path
        self._populate_comment_tree()
        self._update_word_exists_hint()
        self._update_undo_btn()
        self._update_doc_summary_card()

        if show_progress:
            if not self.existing_comments:
                self.status_var.set(self._t("status_loaded_empty"))
            else:
                self.status_var.set(self._t("status_loaded_count", count=len(self.existing_comments)))

    def _update_doc_summary_card(self) -> None:
        if not hasattr(self, "doc_sum_line1_var"):
            return
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            self.doc_sum_line1_var.set(self._t("doc_summary_empty"))
            self.lbl_doc_sum_line1.configure(fg="#6B7280")
            self.doc_sum_line2_var.set("")
            self.doc_sum_line3_var.set("")
            return

        sep = "." if self.ui_lang == "tr" else ","
        pages_fmt = f"{self._pdf_page_count:,}".replace(",", sep) if self._pdf_page_count else "—"
        comm_fmt = f"{len(self.existing_comments):,}".replace(",", sep)
        grp_fmt = f"{self._unique_group_count:,}".replace(",", sep)

        self.lbl_doc_sum_line1.configure(fg="#1F2937")
        self.doc_sum_line1_var.set(self._t("doc_summary_stats", pages=pages_fmt, comments=comm_fmt))
        self.doc_sum_line2_var.set(self._t("doc_summary_groups", groups=grp_fmt))

        pending_entry = self.pending_saves.get(os.path.abspath(pdf_path))
        pending_ops = len(pending_entry.get("ops", [])) if pending_entry else 0
        if pending_ops > 0:
            self.lbl_doc_sum_line3.configure(fg="#B45309")
            self.doc_sum_line3_var.set(self._t("doc_summary_pending_some", count=pending_ops))
        else:
            self.lbl_doc_sum_line3.configure(fg="#6B7280")
            self.doc_sum_line3_var.set(self._t("doc_summary_pending_none"))

    def _update_word_exists_hint(self) -> None:
        word = (self.word_var.get() or "").strip()
        if not word:
            self.word_pos_var.set("")
            self.lbl_word_pos.configure(bg="#FFFFFF", fg="#6B7280")
            self.word_exists_var.set("")
            return
        cleaned = _strip_punct(word) or word
        if self.word_family_var.get():
            pos_code = lookup_word_pos(cleaned, self.lang_code)
            if pos_code:
                self.word_pos_var.set(f"({localize_pos(pos_code, self.ui_lang)})")
                self.lbl_word_pos.configure(bg="#EFF6FF", fg="#1D4ED8")
            else:
                self.word_pos_var.set("(?)")
                self.lbl_word_pos.configure(bg="#F3F4F6", fg="#6B7280")
        else:
            self.word_pos_var.set("")
            self.lbl_word_pos.configure(bg="#FFFFFF", fg="#6B7280")

        if not self.existing_comments:
            self.word_exists_var.set("")
            return
        hit_count = 0
        seen_comments: List[str] = []
        seen_lower: set[str] = set()
        for c in self.existing_comments:
            w_clean = _strip_punct(" ".join((c.word_text or "").split())) or (c.word_text or "").strip()
            s_clean = (c.source_term or "").strip()
            if (s_clean and _words_equal_ci(s_clean, word)) or (w_clean and _words_equal_ci(w_clean, cleaned)):
                hit_count += 1
                base_c = _split_pos_suffix(c.comment_text)[0].replace("\n", " ").strip()
                if base_c and base_c.lower() not in seen_lower:
                    seen_lower.add(base_c.lower())
                    seen_comments.append(f'"{base_c}"')
        if hit_count > 0:
            preview = ", ".join(seen_comments[:3]) + (" ..." if len(seen_comments) > 3 else "")
            self.word_exists_var.set(self._t("word_exists_warn", count=hit_count, comments=preview))
        else:
            self.word_exists_var.set("")

    # ---------------- Geri Al (Undo) ----------------

    def _update_undo_btn(self) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path:
            self.btn_undo.configure(state="disabled")
            return
        stack = self._undo_stacks.get(os.path.abspath(pdf_path)) or []
        self.btn_undo.configure(state="normal" if stack else "disabled")

    def _create_undo_snapshot(self, src_path: str) -> Optional[str]:
        if not src_path or not os.path.isfile(src_path):
            return None
        try:
            fd, snap_path = tempfile.mkstemp(suffix=".pdf", prefix="snap_", dir=self._undo_dir)
            os.close(fd)
            shutil.copy2(src_path, snap_path)
            return snap_path
        except OSError:
            return None

    def _discard_file(self, path: Optional[str]) -> None:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass

    def _push_undo_snapshot(self, abs_target: str, snap_path: Optional[str], prev_ops: List[dict]) -> None:
        if not snap_path or not os.path.isfile(snap_path):
            return
        stack = self._undo_stacks.setdefault(abs_target, [])
        stack.append({"snap": snap_path, "prev_ops": list(prev_ops)})
        while len(stack) > 5:
            dropped = stack.pop(0)
            self._discard_file(dropped.get("snap"))
        self._update_undo_btn()

    def _undo_last_action(self) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            return
        abs_target = os.path.abspath(pdf_path)
        stack = self._undo_stacks.get(abs_target) or []
        if not stack:
            self._update_undo_btn()
            return
        entry = stack.pop()
        snap_path = entry.get("snap")
        prev_ops = entry.get("prev_ops") or []
        if not snap_path or not os.path.isfile(snap_path):
            self._update_undo_btn()
            return

        target_dir = str(Path(abs_target).parent)
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(suffix=".pdf", prefix=".tmp_yorum_", dir=target_dir)
            os.close(fd)
            shutil.copy2(snap_path, tmp_path)
            try:
                os.replace(tmp_path, abs_target)
                tmp_path = None
                old_pending = self.pending_saves.pop(abs_target, None)
                if old_pending:
                    self._discard_file(old_pending.get("tmp"))
                save_pending(self.pending_saves)
                self.status_var.set(self._t("undo_done"))
            except PermissionError:
                old_pending = self.pending_saves.pop(abs_target, None)
                if old_pending:
                    self._discard_file(old_pending.get("tmp"))
                if not prev_ops and old_pending:
                    # Asıl dosya hiç değişmemişti; bekleyen kuyruğu temizlemek yeterli
                    self._discard_file(tmp_path)
                    tmp_path = None
                    save_pending(self.pending_saves)
                    self.status_var.set(self._t("undo_done"))
                else:
                    self.pending_saves[abs_target] = {
                        "tmp": tmp_path,
                        "sig": old_pending.get("sig") if old_pending else file_signature(abs_target),
                        "ops": prev_ops,
                    }
                    tmp_path = None
                    save_pending(self.pending_saves)
                    self._schedule_pending_poll()
                    self.status_var.set(self._t("undo_pending"))
        except Exception as exc:
            self._discard_file(tmp_path)
            stack.append(entry)
            messagebox.showerror(self._t("err_title"), self._t("undo_err", err=exc))
            self._update_undo_btn()
            return

        self._discard_file(snap_path)
        self._update_undo_btn()
        self._scanned_pdf_path = None
        self._scan_current_pdf(show_progress=True)

    # ---------------- Önizleme, Ekleme, Düzenleme ----------------

    def _validate_inputs(self, require_comment: bool = True) -> Optional[tuple]:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            messagebox.showwarning(self._t("warn_missing"), self._t("warn_no_pdf"))
            return None
        word = self.word_var.get().strip()
        if not word:
            messagebox.showwarning(self._t("warn_missing"), self._t("warn_no_word"))
            return None
        comment = self.comment_text.get("1.0", tk.END).strip()
        if require_comment and not comment:
            messagebox.showwarning(self._t("warn_missing"), self._t("warn_no_comment"))
            return None
        return pdf_path, word, comment

    def _set_progress(self, pct: int) -> None:
        if self._progress_reset_job is not None:
            try:
                self.after_cancel(self._progress_reset_job)
            except tk.TclError:
                pass
            self._progress_reset_job = None
        val = max(0, min(100, int(pct)))
        self.progress_var.set(val)
        self.progress_pct_var.set(f"%{val}" if val > 0 else "")
        if val >= 100:
            self._progress_reset_job = self.after(1800, self._clear_progress_bar)

    def _clear_progress_bar(self) -> None:
        self._progress_reset_job = None
        self.progress_var.set(0)
        self.progress_pct_var.set("")

    def _set_busy(self, busy: bool, message: Optional[str] = None) -> None:
        state = "disabled" if busy else "normal"
        self._set_accent_btn_state(self.apply_btn, state)
        self.batch_import_btn.configure(state=state)
        self._set_accent_btn_state(self.replace_btn, state)
        self._set_accent_btn_state(self.delete_btn, state)
        if busy:
            self.btn_undo.configure(state="disabled")
            self._set_progress(0)
        else:
            self._update_undo_btn()
        if message is not None:
            self.status_var.set(message)
        self.configure(cursor="watch" if busy else "")

    def _apply_and_save(self) -> None:
        validated = self._validate_inputs(require_comment=True)
        if not validated:
            return
        pdf_path, word, comment = validated
        abs_target = os.path.abspath(pdf_path)

        pending_entry = self.pending_saves.get(abs_target)
        source_pdf = pending_entry.get("tmp") if pending_entry else pdf_path
        if not source_pdf or not os.path.isfile(source_pdf):
            source_pdf = pdf_path

        style_code = self.selected_style_code
        color_rgb = COMMENT_COLORS.get(self.selected_color_key, COMMENT_COLORS["Sarı"])
        author = self.author_var.get().strip()
        case_sensitive = self.case_sensitive_var.get()
        whole_word, prefix_match = self._match_mode_flags()
        include_family = self.word_family_var.get()
        family_lang = self.lang_code
        pos_tag_lang = self.ui_lang
        page_range = self.page_range_var.get().strip()
        if page_range:
            try:
                parse_page_range(page_range, 10**6)
            except ValueError:
                messagebox.showwarning(self._t("warn_missing"), self._t("warn_bad_page_range"))
                return
        if include_family and not is_language_installed(family_lang):
            messagebox.showinfo(self._t("info_dict_missing_title"), self._t("info_dict_missing_add"))
            return
        skip_duplicates = True

        self._set_busy(True, self._t("status_adding"))

        op = {
            "word": word,
            "comment": comment,
            "style": style_code,
            "color": list(color_rgb),
            "author": author,
            "case_sensitive": case_sensitive,
            "whole_word": whole_word,
            "prefix_match": prefix_match,
            "include_word_family": include_family,
            "word_family_lang": family_lang,
            "pos_tag_lang": pos_tag_lang,
            "page_range": page_range,
        }

        prev_ops_copy = list(pending_entry.get("ops", [])) if pending_entry else []

        def worker() -> None:
            snap_path: Optional[str] = None
            try:
                actual_src = source_pdf if os.path.isfile(source_pdf) else pdf_path
                snap_path = self._create_undo_snapshot(actual_src)
                summary = apply_comments_to_pdf(
                    input_pdf=actual_src,
                    output_pdf=pdf_path,
                    search_term=word,
                    comment_text=comment,
                    annot_style=style_code,
                    color_rgb=color_rgb,
                    author=author,
                    case_sensitive=case_sensitive,
                    whole_word=whole_word,
                    skip_duplicates=skip_duplicates,
                    defer_if_locked=True,
                    prefix_match=prefix_match,
                    include_word_family=include_family,
                    word_family_lang=family_lang,
                    pos_tag_lang=pos_tag_lang,
                    page_range=page_range,
                    progress_cb=lambda p: self.after(0, lambda v=p: self._set_progress(v)),
                )
            except Exception as exc:
                self._discard_file(snap_path)
                self.after(0, lambda e=exc: self._on_apply_error(e))
                return
            self.after(
                0,
                lambda: self._on_apply_done(pdf_path, word, summary, op, snap_path, prev_ops_copy),
            )

        threading.Thread(target=worker, daemon=True).start()

    def _replace_comments(self, delete: bool = False) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            messagebox.showwarning(self._t("warn_missing"), self._t("warn_no_pdf"))
            return
        sel_iids = [i for i in self.comment_tree.selection() if i in self.comment_groups]
        selected = [self.comment_groups[i] for i in sel_iids]
        if not selected:
            messagebox.showwarning(self._t("warn_missing"), self._t("warn_no_selection"))
            return

        is_delete = bool(delete)
        replace_all = False
        include_family = False
        family_lang = self.lang_code
        pos_tag_lang = self.ui_lang

        # Ana grup (super) seçildiyse altındaki tüm varyantları genişlet
        expanded_targets: List[dict] = []
        for g in selected:
            if g.get("mode") == "super":
                for v in g["variants"]:
                    expanded_targets.append(
                        {
                            "word": v["word"],
                            "raw_word": v["raw_word"],
                            "comment": v["comment"],
                            "style": v["style"],
                            "color_name": v["color_name"],
                            "count": v["count"],
                            "mode": "variant",
                            "occurrences": v["occurrences"],
                            "from_super": True,
                        }
                    )
            else:
                expanded_targets.append(g)

        # Varyant (tam yazılış) seçildiyse ve genişletme (tüm kelimeler / kelime ailesi) kapalıysa,
        # sadece o tam yazılışın (ör. sadece Approximate veya sadece app-roximate) konumlarını hedefle
        atomic_targets: List[dict] = []
        for g in expanded_targets:
            occs = g.get("occurrences")
            if g.get("mode") == "variant" and occs and not replace_all and not include_family:
                for occ in occs:
                    atomic_targets.append(
                        {
                            "word": g["word"],
                            "comment": g["comment"],
                            "style": g["style"],
                            "color_name": g["color_name"],
                            "count": 1,
                            "mode": "single",
                            "page_index": occ.page_index,
                            "rect": list(occ.rect) if occ.rect else None,
                            "from_super": g.get("from_super", False),
                        }
                    )
            else:
                atomic_targets.append(g)

        items: List[dict] = []
        seen = set()

        if is_delete:
            sel_set = set(sel_iids)
            total_to_del = 0
            for iid in sel_iids:
                anc = self.comment_tree.parent(iid)
                covered = False
                while anc:
                    if anc in sel_set:
                        covered = True
                        break
                    anc = self.comment_tree.parent(anc)
                if not covered:
                    total_to_del += self.comment_groups[iid]["count"]
            if not messagebox.askyesno(
                self._t("confirm_del_title"),
                self._t("confirm_del_body", rows=len(selected), count=total_to_del),
            ):
                return
            for g in atomic_targets:
                is_single = g.get("mode") == "single"
                word = None if (replace_all and not is_single) else (g["word"] or None)
                old_style = None if (replace_all and not is_single) else g["style"]
                p_idx = g.get("page_index") if is_single else None
                p_rect = g.get("rect") if is_single else None
                key = ("DEL", g["comment"], word, old_style, include_family, p_idx, tuple(p_rect) if p_rect else None)
                if key in seen:
                    continue
                seen.add(key)
                items.append(
                    {
                        "old": g["comment"],
                        "new": "",
                        "partial": False,
                        "word": word,
                        "old_style": old_style,
                        "delete": True,
                        "include_word_family": include_family and not is_single,
                        "word_family_lang": family_lang,
                        "pos_tag_lang": pos_tag_lang,
                        "page_index": p_idx,
                        "rect": p_rect,
                    }
                )
        else:
            new_text = self.new_comment_var.get().strip()
            new_style = self.replace_style_code
            new_color_key = self.replace_color_key
            new_color = list(COMMENT_COLORS[new_color_key]) if new_color_key in COMMENT_COLORS else None
            if not new_text and not new_style and not new_color:
                messagebox.showwarning(self._t("warn_missing"), self._t("warn_no_change_input"))
                return

            for g in atomic_targets:
                # Ana gruptan geliyorsa türevin (sf.)/(adj.) etiketini koru
                if new_text and g.get("from_super"):
                    _base_old, old_pos = _split_pos_suffix(g["comment"])
                    effective_new_text = f"{new_text} ({old_pos})" if old_pos else new_text
                else:
                    effective_new_text = new_text or g["comment"].strip()
                text_changes = g["comment"].strip() != effective_new_text
                style_changes = bool(new_style and new_style != g["style"])
                color_changes = bool(new_color and new_color_key != g["color_name"])
                if not text_changes and not style_changes and not color_changes:
                    continue
                is_single = g.get("mode") == "single"
                word = None if (replace_all and not is_single) else (g["word"] or None)
                old_style = None if (replace_all and not is_single) else g["style"]
                p_idx = g.get("page_index") if is_single else None
                p_rect = g.get("rect") if is_single else None
                key = (g["comment"], word, old_style, new_style, new_color_key, include_family, p_idx, tuple(p_rect) if p_rect else None)
                if key in seen:
                    continue
                seen.add(key)
                items.append(
                    {
                        "old": g["comment"],
                        "new": effective_new_text,
                        "partial": False,
                        "word": word,
                        "old_style": old_style,
                        "new_style": new_style,
                        "new_color": new_color,
                        "include_word_family": include_family and not is_single,
                        "word_family_lang": family_lang,
                        "pos_tag_lang": pos_tag_lang,
                        "page_index": p_idx,
                        "rect": p_rect,
                    }
                )
            if not items:
                messagebox.showwarning(self._t("warn_missing"), self._t("warn_same_values"))
                return

        abs_target = os.path.abspath(pdf_path)
        pending_entry = self.pending_saves.get(abs_target)
        source_pdf = pending_entry.get("tmp") if pending_entry else pdf_path
        if not source_pdf or not os.path.isfile(source_pdf):
            source_pdf = pdf_path

        if not is_delete and len(selected) == 1:
            g0 = selected[0]
            self._reselect_target = (
                (g0.get("word") or "").lower(),
                (new_text or g0["comment"]).strip().lower(),
                new_style or g0.get("style"),
                new_color_key or g0.get("color_name"),
            )
        else:
            self._reselect_target = None

        op = {"kind": "replace", "delete": is_delete, "items": items, "case_sensitive": False}
        label = ", ".join(f'"{g["word"] or self._t("sticky_placeholder")}"' for g in selected[:3])
        prev_ops_copy = list(pending_entry.get("ops", [])) if pending_entry else []
        self._set_busy(True, self._t("status_deleting") if is_delete else self._t("status_updating"))

        def worker() -> None:
            snap_path: Optional[str] = None
            try:
                actual_src = source_pdf if os.path.isfile(source_pdf) else pdf_path
                snap_path = self._create_undo_snapshot(actual_src)
                summary = replace_comments_batch(
                    input_pdf=actual_src,
                    output_pdf=pdf_path,
                    items=items,
                    case_sensitive=False,
                    defer_if_locked=True,
                    progress_cb=lambda p: self.after(0, lambda v=p: self._set_progress(v)),
                )
            except Exception as exc:
                self._discard_file(snap_path)
                self.after(0, lambda e=exc: self._on_apply_error(e))
                return
            self.after(
                0,
                lambda: self._on_apply_done(pdf_path, label, summary, op, snap_path, prev_ops_copy),
            )

        threading.Thread(target=worker, daemon=True).start()

    def _on_apply_error(self, exc: Exception) -> None:
        self._set_busy(False, self._t("status_apply_err"))
        messagebox.showerror(self._t("err_title"), self._t("err_apply_body", err=exc))

    def _show_dont_show_dialog(self, title: str, message: str, setting_key: str) -> None:
        """'Bir daha gösterme' kutucuklu bilgilendirme penceresi."""
        if self.settings.get(setting_key):
            return
        dlg = tk.Toplevel(self)
        dlg.title(title)
        dlg.configure(bg="#F5F7FA")
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()

        body = ttk.Frame(dlg, padding=16)
        body.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            body,
            text=message,
            style="Bg.TLabel",
            foreground="#1F2937",
            wraplength=420,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 12))

        dont_show_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            body,
            text=self._t("chk_dont_show_again"),
            variable=dont_show_var,
            bg="#F5F7FA",
            activebackground="#F5F7FA",
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(anchor=tk.W, pady=(0, 12))

        def _ok() -> None:
            if dont_show_var.get():
                self.settings[setting_key] = True
                self._save_settings_now()
            dlg.destroy()

        btn_row = ttk.Frame(body)
        btn_row.pack(fill=tk.X)
        ok_btn = ttk.Button(btn_row, text=self._t("btn_ok"), style="Primary.TButton", command=_ok)
        ok_btn.pack(side=tk.RIGHT)
        dlg.bind("<Return>", lambda _e: _ok())
        dlg.bind("<Escape>", lambda _e: _ok())

        dlg.update_idletasks()
        dw, dh = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
        px = self.winfo_rootx() + max(0, (self.winfo_width() - dw) // 2)
        py = self.winfo_rooty() + max(0, (self.winfo_height() - dh) // 2)
        dlg.geometry(f"+{px}+{py}")
        ok_btn.focus_set()
        self.wait_window(dlg)

    def _on_apply_done(
        self,
        output_path: str,
        word: str,
        summary: object,
        op: dict,
        snap_path: Optional[str] = None,
        prev_ops: Optional[List[dict]] = None,
    ) -> None:
        self._set_busy(False)
        self.last_output_path = output_path
        self.open_result_btn.configure(state="normal")
        abs_target = os.path.abspath(output_path)
        same_pdf = os.path.abspath(self.pdf_path_var.get().strip() or ".") == abs_target

        is_replace = op.get("kind") == "replace"
        if summary.added_count == 0:
            self._discard_file(snap_path)
            if is_replace:
                msg = (
                    self._t("res_not_found_edit", word=word)
                    if summary.total_matches == 0
                    else self._t("res_already_new")
                )
            elif summary.total_matches == 0:
                msg = self._t("res_not_found_add", word=word)
            else:
                msg = self._t("res_all_dup", total=summary.total_matches)
            self.status_var.set(msg)
            messagebox.showinfo(self._t("res_title"), msg)
            return

        self._push_undo_snapshot(abs_target, snap_path, prev_ops or [])

        old_entry = self.pending_saves.pop(abs_target, None)
        if old_entry:
            old_tmp = old_entry.get("tmp")
            if old_tmp and old_tmp != summary.pending_tmp_path and os.path.exists(old_tmp):
                try:
                    os.remove(old_tmp)
                except OSError:
                    pass

        pages_str = ", ".join(str(p) for p in summary.pages_affected[:20])
        if len(summary.pages_affected) > 20:
            pages_str += f" ... (+{len(summary.pages_affected) - 20})"

        if is_replace:
            detail = self._t(
                "detail_deleted" if op.get("delete") else "detail_updated",
                count=summary.added_count,
            )
        elif op.get("kind") == "batch_add":
            detail = self._t(
                "detail_batch_added",
                matched=summary.words_matched,
                total_words=summary.total_words,
                count=summary.added_count,
            )
        else:
            detail = self._t("detail_added", total=summary.total_matches, count=summary.added_count)
        if summary.skipped_duplicates:
            detail += self._t("detail_skipped", count=summary.skipped_duplicates)
        detail += self._t("detail_pages", pages=pages_str) if pages_str else "."

        affected_0 = [p - 1 for p in (summary.pages_affected or []) if p >= 1]
        if summary.pending_tmp_path:
            self.pending_saves[abs_target] = {
                "tmp": summary.pending_tmp_path,
                "sig": old_entry.get("sig") if old_entry else file_signature(abs_target),
                "ops": (old_entry.get("ops", []) if old_entry else []) + [op],
            }
            save_pending(self.pending_saves)
            self._schedule_pending_poll()
            self._update_doc_summary_card()
            if same_pdf:
                # Yalnızca değişen sayfalardan tabloyu anında güncelle (30-80ms!)
                self._scan_current_pdf(show_progress=False, only_pages=affected_0 or None)
            self.status_var.set(self._t("status_pending", detail=detail))
            if is_replace and op.get("delete"):
                self._show_dont_show_dialog(
                    self._t("info_pending_del_title"),
                    self._t("info_pending_del_body", detail=detail),
                    "hide_pending_delete_warning",
                )
            else:
                self._show_dont_show_dialog(
                    self._t("info_pending_title"),
                    self._t("info_pending_body", detail=detail),
                    "hide_pending_warning",
                )
        else:
            if same_pdf:
                self._scan_current_pdf(show_progress=False, only_pages=affected_0 or None)
            self.status_var.set(self._t("status_done", detail=detail, path=output_path))
            messagebox.showinfo(self._t("info_done_title"), self._t("info_done_body", detail=detail))

    # ---------------- Bekleyen Kayıtlar & Ayarlar ----------------

    def _schedule_pending_poll(self) -> None:
        if self._poll_job is None and self.pending_saves:
            self._poll_job = self.after(1500, self._poll_pending_saves)

    def _poll_pending_saves(self) -> None:
        self._poll_job = None
        if self._polling or not self.pending_saves:
            return
        self._polling = True
        snapshot = dict(self.pending_saves)

        def worker() -> None:
            results = {target: finalize_entry(target, entry) for target, entry in snapshot.items()}
            self.after(0, lambda r=results: self._on_poll_results(r))

        threading.Thread(target=worker, daemon=True).start()

    def _on_poll_results(self, results: Dict[str, str]) -> None:
        self._polling = False
        applied: List[str] = []
        for target_path, result in results.items():
            if result in (RESULT_APPLIED, RESULT_GONE):
                self.pending_saves.pop(target_path, None)
                if result == RESULT_APPLIED:
                    applied.append(target_path)
            elif result == RESULT_ERROR:
                entry = self.pending_saves.pop(target_path, None)
                if entry and entry.get("tmp") and os.path.exists(entry["tmp"]):
                    try:
                        os.remove(entry["tmp"])
                    except OSError:
                        pass
                self.status_var.set(self._t("status_poll_err", name=Path(target_path).name))
        save_pending(self.pending_saves)

        if applied:
            names = ", ".join(Path(p).name for p in applied)
            self.status_var.set(self._t("status_autosaved", names=names))
            self.last_output_path = applied[-1]
            self.open_result_btn.configure(state="normal")
            self._update_doc_summary_card()
            cur_pdf = self.pdf_path_var.get().strip()
            if cur_pdf and os.path.abspath(cur_pdf) in applied:
                self._scan_current_pdf(show_progress=False)

        if self.pending_saves:
            self._poll_job = self.after(1500, self._poll_pending_saves)

    def _restore_settings(self) -> None:
        s = self.settings
        if s.get("color") in COMMENT_COLORS:
            self.selected_color_key = s["color"]
        if s.get("style_code") in STYLE_CODES:
            self.selected_style_code = s["style_code"]
        if s.get("match_mode") in MATCH_MODE_CODES:
            self.selected_match_mode = s["match_mode"]
        elif isinstance(s.get("whole_word"), bool):
            if not s["whole_word"]:
                self.selected_match_mode = "substring"
            elif s.get("prefix_match") is False:
                self.selected_match_mode = "exact"
            else:
                self.selected_match_mode = "prefix"
        if isinstance(s.get("author"), str) and s["author"].strip():
            self.author_var.set(s["author"])
        for key, var in (
            ("word_family", self.word_family_var),
            ("case_sensitive", self.case_sensitive_var),
            ("show_pos_column", self.show_pos_col_var),
        ):
            if isinstance(s.get(key), bool):
                var.set(s[key])
        if isinstance(s.get("word_family_lang"), str) and any(
            c == s["word_family_lang"] for c, _, _ in SUPPORTED_LANGUAGES
        ):
            self.lang_code = s["word_family_lang"]

        self.word_family_var.trace_add("write", lambda *_: self._update_word_exists_hint())
        self.show_pos_col_var.trace_add("write", lambda *_: self._sync_pos_column_visibility())
        for var in (
            self.author_var,
            self.word_family_var,
            self.case_sensitive_var,
            self.show_pos_col_var,
        ):
            var.trace_add("write", lambda *_: self._save_settings_now())
        self._settings_ready = True

    def _save_settings_now(self) -> None:
        if not getattr(self, "_settings_ready", False):
            return
        self.settings.update(
            {
                "ui_lang": self.ui_lang,
                "color": self.selected_color_key,
                "style_code": self.selected_style_code,
                "match_mode": self.selected_match_mode,
                "author": self.author_var.get(),
                "word_family": self.word_family_var.get(),
                "word_family_lang": self.lang_code,
                "case_sensitive": self.case_sensitive_var.get(),
                "show_pos_column": self.show_pos_col_var.get(),
            }
        )
        save_settings(self.settings)

    def _on_close(self) -> None:
        self._save_settings_now()
        save_pending(self.pending_saves)
        if self.pending_saves:
            self._show_dont_show_dialog(
                self._t("info_close_pending_title"),
                self._t("info_close_pending_body"),
                "hide_close_pending_warning",
            )
        if getattr(self, "_undo_dir", None) and os.path.isdir(self._undo_dir):
            shutil.rmtree(self._undo_dir, ignore_errors=True)
        self.destroy()

    def _sync_open_pdf_btn(self) -> None:
        if not hasattr(self, "open_result_btn"):
            return
        target = self.pdf_path_var.get().strip()
        ready = (bool(target) and os.path.isfile(target)) or (
            bool(self.last_output_path) and os.path.isfile(self.last_output_path)
        )
        self.open_result_btn.configure(state="normal" if ready else "disabled")
        self._update_doc_summary_card()

    def _apply_window_icon(self) -> None:
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        ico = base / "app_icon.ico"
        if ico.is_file():
            try:
                self.iconbitmap(default=str(ico))
            except tk.TclError:
                pass
        png = base / "app_icon.png"
        if png.is_file():
            try:
                self._icon_photo = tk.PhotoImage(file=str(png))
                self.iconphoto(True, self._icon_photo)
            except tk.TclError:
                pass
        if sys.platform == "win32" and ico.is_file():
            # Windows görev çubuğu (ICON_BIG) ve başlık çubuğu (ICON_SMALL) için açık WM_SETICON
            self.after(20, lambda p=str(ico): self._set_win32_taskbar_icon(p))

    def _set_win32_taskbar_icon(self, ico_path: str) -> None:
        try:
            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [ctypes.c_void_p]
            user32.GetParent.restype = ctypes.c_void_p
            user32.LoadImageW.restype = ctypes.c_void_p
            user32.LoadImageW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
            ]
            user32.SendMessageW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint,
                ctypes.c_size_t,
                ctypes.c_void_p,
            ]
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            WM_SETICON = 0x0080
            self.update_idletasks()
            hwnd = user32.GetParent(self.winfo_id()) or self.winfo_id()
            h_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            h_small = user32.LoadImageW(None, ico_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            if h_big:
                user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
                self._hicon_big = h_big
            if h_small:
                user32.SendMessageW(hwnd, WM_SETICON, 0, h_small)
                self._hicon_small = h_small
        except Exception:
            pass

    def _open_last_output(self) -> None:
        target = self.pdf_path_var.get().strip()
        if target and os.path.isfile(target):
            os.startfile(target)
        elif self.last_output_path and os.path.isfile(self.last_output_path):
            os.startfile(self.last_output_path)


def main() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PdfBatchCommenter.DesktopApp")
        except Exception:
            pass
    app = PdfBatchCommentApp()
    app.mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
