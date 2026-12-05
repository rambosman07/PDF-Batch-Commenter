"""
PDF Toplu Yorum Uygulaması (Windows Masaüstü Arayüzü)
Adobe Acrobat Reader ve Pro ile tam uyumlu yerli PDF yorumları ekler.
"""

from __future__ import annotations

import getpass
import multiprocessing
import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

from pending_store import (
    RESULT_APPLIED,
    RESULT_ERROR,
    RESULT_GONE,
    file_signature,
    finalize_entry,
    load_pending,
    save_pending,
)
from pdf_engine import (
    ANNOT_TYPE_HIGHLIGHT,
    ANNOT_TYPE_STICKY_NOTE,
    ANNOT_TYPE_UNDERLINE,
    COMMENT_COLORS,
    ExistingComment,
    apply_comments_to_pdf,
    color_name_from_rgb,
    preview_matches_with_family,
    replace_comments_batch,
    scan_existing_comments,
)
from settings_store import load_settings, save_settings
from word_families import (
    SUPPORTED_LANGUAGES,
    download_language_dict,
    is_language_installed,
)


STYLE_OPTIONS = [
    ("Vurgulu Yorum (Highlight + Not)", ANNOT_TYPE_HIGHLIGHT),
    ("Altı Çizili Yorum (Underline + Not)", ANNOT_TYPE_UNDERLINE),
    ("Yapışkan Not (Sticky Note)", ANNOT_TYPE_STICKY_NOTE),
]

REPLACE_STYLE_OPTIONS = [("Değiştirme (Mevcut kalsın)", None)] + STYLE_OPTIONS
REPLACE_COLOR_OPTIONS = ["Değiştirme (Mevcut kalsın)"] + list(COMMENT_COLORS.keys())

ANNOT_TYPE_LABELS = {
    "highlight": "Vurgulu",
    "underline": "Altı Çizili",
    "text": "Yapışkan Not",
    "squiggly": "Dalgalı",
    "strikeout": "Üstü Çizili",
    "freetext": "Metin Kutusu",
}

COLOR_HEX = {
    "Sarı": "#FFEB3B",
    "Yeşil": "#8CED8C",
    "Mavi": "#87CEFA",
    "Pembe": "#FFADC7",
    "Turuncu": "#FFB84D",
}


class PdfBatchCommentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("PDF Toplu Yorum Ekleme — Adobe Acrobat & ONLYOFFICE Uyumlu")
        self.geometry("780x760")
        self.minsize(700, 700)
        self.configure(bg="#F5F7FA")

        self.settings = load_settings()
        self._settings_ready = False
        self.existing_comments: List[ExistingComment] = []
        self.last_output_path: Optional[str] = None
        self.pending_saves: Dict[str, dict] = load_pending()  # abs_target_pdf -> {tmp, sig, ops}
        self._poll_job: Optional[str] = None
        self._polling = False

        self._setup_styles()
        self._build_ui()
        self._restore_settings()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if self.pending_saves:
            names = ", ".join(Path(p).name for p in self.pending_saves)
            self.status_var.set(
                f"Daha önce bekletilen yorumlar yüklendi ({names}). "
                "PDF kapalıysa otomatik eklenecek, açıksa kapatıldığında eklenecek."
            )
            self._poll_job = self.after(300, self._poll_pending_saves)

    def _setup_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except tk.TclError:
            style.theme_use("clam")

        style.configure("TFrame", background="#F5F7FA")
        style.configure("Card.TLabelframe", background="#FFFFFF", padding=12)
        style.configure(
            "Card.TLabelframe.Label",
            background="#F5F7FA",
            foreground="#1F2937",
            font=("Segoe UI", 10, "bold"),
        )
        style.configure("TLabel", background="#FFFFFF", foreground="#1F2937", font=("Segoe UI", 9))
        style.configure("Bg.TLabel", background="#F5F7FA", foreground="#4B5563", font=("Segoe UI", 9))
        style.configure(
            "Title.TLabel",
            background="#F5F7FA",
            foreground="#111827",
            font=("Segoe UI", 14, "bold"),
        )
        style.configure("TCheckbutton", background="#FFFFFF", font=("Segoe UI", 9))
        style.configure("TButton", font=("Segoe UI", 9), padding=(10, 5))
        style.configure(
            "Primary.TButton",
            font=("Segoe UI", 9, "bold"),
            padding=(14, 6),
        )

    def _build_ui(self) -> None:
        container = ttk.Frame(self, padding=16)
        container.pack(fill=tk.BOTH, expand=True)

        # Başlık
        header = ttk.Frame(container)
        header.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(header, text="PDF Toplu Yorum Ekleme", style="Title.TLabel").pack(anchor=tk.W)
        ttk.Label(
            header,
            text="Bir kelimenin geçtiği tüm sayfalara Adobe Acrobat ve ONLYOFFICE uyumlu gerçek PDF yorumları ekleyin.",
            style="Bg.TLabel",
        ).pack(anchor=tk.W, pady=(2, 0))

        # 1. PDF Dosyası Seçimi
        file_frame = ttk.LabelFrame(container, text="1. PDF Dosyası", style="Card.TLabelframe")
        file_frame.pack(fill=tk.X, pady=(0, 10))
        file_frame.columnconfigure(0, weight=1)

        self.pdf_path_var = tk.StringVar()
        path_entry = ttk.Entry(file_frame, textvariable=self.pdf_path_var, font=("Segoe UI", 9))
        path_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        ttk.Button(file_frame, text="PDF Seç...", command=self._select_pdf).grid(row=0, column=1)

        # 2. PDF'teki Mevcut Yorumdan Otomatik Doldur
        existing_frame = ttk.LabelFrame(
            container,
            text="2. PDF'teki Mevcut Yorumdan Kopyala (İsteğe Bağlı)",
            style="Card.TLabelframe",
        )
        existing_frame.pack(fill=tk.X, pady=(0, 10))
        existing_frame.columnconfigure(0, weight=1)

        self.existing_status_var = tk.StringVar(
            value="Bir PDF seçtiğinizde, Acrobat veya ONLYOFFICE'te daha önce eklediğiniz yorumlar burada otomatik listelenir."
        )
        ttk.Label(
            existing_frame,
            textvariable=self.existing_status_var,
            foreground="#4B5563",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        self.existing_combo_var = tk.StringVar()
        self.existing_combo = ttk.Combobox(
            existing_frame,
            textvariable=self.existing_combo_var,
            state="disabled",
            font=("Segoe UI", 9),
        )
        self.existing_combo.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        self.existing_combo.bind("<<ComboboxSelected>>", self._on_existing_selected)

        self.rescan_btn = ttk.Button(
            existing_frame,
            text="Yeniden Tara",
            command=self._scan_current_pdf,
            state="disabled",
        )
        self.rescan_btn.grid(row=1, column=1)

        # Sekmeler: 1) Yorum Ekle  2) Yorumları Toplu Değiştir
        notebook = ttk.Notebook(container)
        notebook.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        tab_add = ttk.Frame(notebook, padding=8)
        tab_replace = ttk.Frame(notebook, padding=8)
        notebook.add(tab_add, text="  Kelimeye Yorum Ekle  ")
        notebook.add(tab_replace, text="  Yorumları Toplu Değiştir  ")
        self._build_replace_tab(tab_replace)

        # 3. Kelime ve Yorum Ayarları
        form_frame = ttk.LabelFrame(
            tab_add, text="3. Kelime ve Yorum Ayarları", style="Card.TLabelframe"
        )
        form_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        form_frame.columnconfigure(1, weight=1)
        form_frame.rowconfigure(1, weight=1)

        # Aranan kelime
        ttk.Label(form_frame, text="Aranan Kelime / İfade:").grid(
            row=0, column=0, sticky="w", padx=(0, 10), pady=(0, 8)
        )
        self.word_var = tk.StringVar()
        ttk.Entry(form_frame, textvariable=self.word_var, font=("Segoe UI", 10)).grid(
            row=0, column=1, columnspan=3, sticky="ew", pady=(0, 8)
        )

        # Yorum metni
        ttk.Label(form_frame, text="Yorum Metni:").grid(
            row=1, column=0, sticky="nw", padx=(0, 10), pady=(2, 8)
        )
        comment_wrap = tk.Frame(form_frame, bg="#FFFFFF")
        comment_wrap.grid(row=1, column=1, columnspan=3, sticky="nsew", pady=(0, 8))
        comment_wrap.columnconfigure(0, weight=1)
        comment_wrap.rowconfigure(0, weight=1)

        self.comment_text = tk.Text(
            comment_wrap,
            height=4,
            font=("Segoe UI", 9),
            wrap=tk.WORD,
            relief=tk.SOLID,
            borderwidth=1,
            padx=6,
            pady=4,
        )
        self.comment_text.grid(row=0, column=0, sticky="nsew")
        comment_scroll = ttk.Scrollbar(comment_wrap, orient=tk.VERTICAL, command=self.comment_text.yview)
        comment_scroll.grid(row=0, column=1, sticky="ns")
        self.comment_text.configure(yscrollcommand=comment_scroll.set)

        # Yorum tipi & renk
        ttk.Label(form_frame, text="Yorum Tipi:").grid(
            row=2, column=0, sticky="w", padx=(0, 10), pady=(0, 8)
        )
        self.style_var = tk.StringVar(value=STYLE_OPTIONS[0][0])
        style_combo = ttk.Combobox(
            form_frame,
            textvariable=self.style_var,
            values=[label for label, _ in STYLE_OPTIONS],
            state="readonly",
            font=("Segoe UI", 9),
        )
        style_combo.grid(row=2, column=1, sticky="ew", padx=(0, 12), pady=(0, 8))

        ttk.Label(form_frame, text="Renk:").grid(row=2, column=2, sticky="w", padx=(0, 6), pady=(0, 8))
        color_wrap = tk.Frame(form_frame, bg="#FFFFFF")
        color_wrap.grid(row=2, column=3, sticky="e", pady=(0, 8))

        self.color_var = tk.StringVar(value="Sarı")
        color_combo = ttk.Combobox(
            color_wrap,
            textvariable=self.color_var,
            values=list(COMMENT_COLORS.keys()),
            state="readonly",
            width=10,
            font=("Segoe UI", 9),
        )
        color_combo.pack(side=tk.LEFT)
        color_combo.bind("<<ComboboxSelected>>", self._update_color_swatch)

        self.color_swatch = tk.Label(
            color_wrap,
            width=3,
            bg=COLOR_HEX["Sarı"],
            relief=tk.SOLID,
            borderwidth=1,
        )
        self.color_swatch.pack(side=tk.LEFT, padx=(6, 0))

        # Yazar adı
        ttk.Label(form_frame, text="Yazar Adı:").grid(
            row=3, column=0, sticky="w", padx=(0, 10), pady=(0, 8)
        )
        self.author_var = tk.StringVar(value=getpass.getuser())
        ttk.Entry(form_frame, textvariable=self.author_var, font=("Segoe UI", 9)).grid(
            row=3, column=1, columnspan=3, sticky="ew", pady=(0, 8)
        )

        # Seçenekler
        opts_frame = tk.Frame(form_frame, bg="#FFFFFF")
        opts_frame.grid(row=4, column=0, columnspan=4, sticky="w", pady=(2, 0))

        self.whole_word_var = tk.BooleanVar(value=True)
        self.prefix_match_var = tk.BooleanVar(value=True)
        self.word_family_var = tk.BooleanVar(value=False)
        self.case_sensitive_var = tk.BooleanVar(value=False)
        self.skip_duplicates_var = tk.BooleanVar(value=True)

        ttk.Checkbutton(
            opts_frame,
            text="Sadece tam kelime eşleşmesi",
            variable=self.whole_word_var,
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(
            opts_frame,
            text="Ekli/çoğul hallerini de dahil et (introduction → introductions)",
            variable=self.prefix_match_var,
        ).pack(side=tk.LEFT)

        opts_frame_b = tk.Frame(form_frame, bg="#FFFFFF")
        opts_frame_b.grid(row=5, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            opts_frame_b,
            text="Kelime ailesi (adj./v./n./adv.)",
            variable=self.word_family_var,
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Label(opts_frame_b, text="Dil:").pack(side=tk.LEFT, padx=(0, 4))
        self.lang_code = "en"
        self.lang_combo_var = tk.StringVar()
        self.lang_combo = ttk.Combobox(
            opts_frame_b,
            textvariable=self.lang_combo_var,
            state="readonly",
            width=19,
            font=("Segoe UI", 9),
        )
        self.lang_combo.pack(side=tk.LEFT, padx=(0, 6))
        self.lang_combo.bind("<<ComboboxSelected>>", self._on_lang_selected)

        self.lang_dl_btn = ttk.Button(
            opts_frame_b,
            text="İndir",
            command=self._download_selected_lang,
        )
        self.lang_status_lbl = ttk.Label(
            opts_frame_b,
            text="✓ Yüklü",
            foreground="#059669",
        )
        self._refresh_lang_combo()

        opts_frame_c = tk.Frame(form_frame, bg="#FFFFFF")
        opts_frame_c.grid(row=6, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            opts_frame_c,
            text="Büyük/küçük harf duyarlı",
            variable=self.case_sensitive_var,
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(
            opts_frame_c,
            text="Aynı yerde aynı yorum varsa tekrar ekleme",
            variable=self.skip_duplicates_var,
        ).pack(side=tk.LEFT)

        # 4. İşlem Butonları ve Sonuç
        action_frame = ttk.Frame(tab_add)
        action_frame.pack(fill=tk.X, pady=(0, 8))

        self.preview_btn = ttk.Button(
            action_frame,
            text="Eşleşmeleri Önizle",
            command=self._preview,
        )
        self.preview_btn.pack(side=tk.LEFT)

        self.open_result_btn = ttk.Button(
            action_frame,
            text="PDF'i Aç",
            command=self._open_last_output,
            state="disabled",
        )
        self.open_result_btn.pack(side=tk.LEFT, padx=(8, 0))

        self.apply_btn = ttk.Button(
            action_frame,
            text="Yorumları Ekle ve Kaydet",
            style="Primary.TButton",
            command=self._apply_and_save,
        )
        self.apply_btn.pack(side=tk.RIGHT)

        # Durum alanı
        status_frame = ttk.LabelFrame(container, text="Durum", style="Card.TLabelframe")
        status_frame.pack(fill=tk.X)

        self.status_var = tk.StringVar(value="Hazır. Başlamak için bir PDF dosyası seçin.")
        ttk.Label(
            status_frame,
            textvariable=self.status_var,
            wraplength=690,
            justify=tk.LEFT,
            foreground="#1F2937",
        ).pack(anchor=tk.W, fill=tk.X)

    def _build_replace_tab(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(
            parent,
            text="Eklenmiş yorumlar — kelimeye tıkla, yorumunu değiştir",
            style="Card.TLabelframe",
        )
        box.pack(fill=tk.BOTH, expand=True)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)

        top = tk.Frame(box, bg="#FFFFFF")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(
            top,
            text="PDF'teki yorumlu kelimeler aşağıda listelenir. Bir veya birden çok satır seç (Ctrl / Shift).",
            foreground="#4B5563",
        ).pack(side=tk.LEFT)
        ttk.Button(top, text="Listeyi Yenile", command=lambda: self._scan_current_pdf(autofill=False)).pack(
            side=tk.RIGHT
        )

        tree_wrap = tk.Frame(box, bg="#FFFFFF")
        tree_wrap.grid(row=1, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)

        self._tree_headings = {
            "word": "Kelime",
            "comment": "Mevcut Yorum",
            "style": "Tip",
            "color": "Renk",
            "count": "Adet",
            "pages": "Sayfalar",
        }
        self._tree_sort_col = "word"
        self._tree_sort_reverse = False

        self.comment_tree = ttk.Treeview(
            tree_wrap,
            columns=("word", "comment", "style", "color", "count", "pages"),
            show="headings",
            selectmode="extended",
            height=7,
        )
        for col, title in self._tree_headings.items():
            self.comment_tree.heading(
                col,
                text=title,
                command=lambda c=col: self._sort_comment_tree(c),
            )
        self._update_tree_heading_arrows()
        self.comment_tree.column("word", width=110, anchor="w")
        self.comment_tree.column("comment", width=200, anchor="w")
        self.comment_tree.column("style", width=85, anchor="center", stretch=False)
        self.comment_tree.column("color", width=70, anchor="center", stretch=False)
        self.comment_tree.column("count", width=42, anchor="center", stretch=False)
        self.comment_tree.column("pages", width=95, anchor="w")
        self.comment_tree.grid(row=0, column=0, sticky="nsew")
        tree_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.comment_tree.yview)
        tree_scroll.grid(row=0, column=1, sticky="ns")
        self.comment_tree.configure(yscrollcommand=tree_scroll.set)
        self.comment_tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.comment_groups: Dict[str, dict] = {}

        form = tk.Frame(box, bg="#FFFFFF")
        form.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Yeni yorum metni:").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=(0, 6))
        self.new_comment_var = tk.StringVar()
        self.new_comment_entry = ttk.Entry(form, textvariable=self.new_comment_var, font=("Segoe UI", 10))
        self.new_comment_entry.grid(row=0, column=1, columnspan=3, sticky="ew", pady=(0, 6))

        ttk.Label(form, text="Yeni yorum tipi:").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(0, 6))
        self.replace_style_var = tk.StringVar(value=REPLACE_STYLE_OPTIONS[0][0])
        self.replace_style_combo = ttk.Combobox(
            form,
            textvariable=self.replace_style_var,
            values=[label for label, _ in REPLACE_STYLE_OPTIONS],
            state="readonly",
            font=("Segoe UI", 9),
        )
        self.replace_style_combo.grid(row=1, column=1, sticky="ew", padx=(0, 12), pady=(0, 6))

        ttk.Label(form, text="Yeni renk:").grid(row=1, column=2, sticky="w", padx=(0, 6), pady=(0, 6))
        rep_color_wrap = tk.Frame(form, bg="#FFFFFF")
        rep_color_wrap.grid(row=1, column=3, sticky="e", pady=(0, 6))

        self.replace_color_var = tk.StringVar(value=REPLACE_COLOR_OPTIONS[0])
        self.replace_color_combo = ttk.Combobox(
            rep_color_wrap,
            textvariable=self.replace_color_var,
            values=REPLACE_COLOR_OPTIONS,
            state="readonly",
            width=22,
            font=("Segoe UI", 9),
        )
        self.replace_color_combo.pack(side=tk.LEFT)
        self.replace_color_combo.bind("<<ComboboxSelected>>", self._update_replace_color_swatch)

        self.replace_color_swatch = tk.Label(
            rep_color_wrap,
            width=3,
            bg="#FFFFFF",
            relief=tk.SOLID,
            borderwidth=1,
        )
        self.replace_color_swatch.pack(side=tk.LEFT, padx=(6, 0))

        self.replace_all_same_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            form,
            text="Seçili yorumu PDF'teki TÜM kelimelerde uygula (sadece seçili kelimede değil)",
            variable=self.replace_all_same_var,
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(0, 4))

        self.replace_delete_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            form,
            text="Seçili kelimelerin yorumlarını tamamen sil",
            variable=self.replace_delete_var,
            command=self._on_delete_toggle,
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(0, 8))

        self.replace_btn = ttk.Button(
            form,
            text="Seçili Kelimelerin Yorumunu Değiştir ve Kaydet",
            style="Primary.TButton",
            command=self._replace_comments,
        )
        self.replace_btn.grid(row=4, column=0, columnspan=4, sticky="e")

    def _update_replace_color_swatch(self, _event: object = None) -> None:
        name = self.replace_color_var.get()
        self.replace_color_swatch.configure(bg=COLOR_HEX.get(name, "#FFFFFF"))

    def _on_delete_toggle(self) -> None:
        deleting = self.replace_delete_var.get()
        entry_state = "disabled" if deleting else "normal"
        combo_state = "disabled" if deleting else "readonly"
        self.new_comment_entry.configure(state=entry_state)
        self.replace_style_combo.configure(state=combo_state)
        self.replace_color_combo.configure(state=combo_state)
        self.replace_btn.configure(
            text="Seçili Yorumları Sil ve Kaydet"
            if deleting
            else "Seçili Kelimelerin Yorumunu Değiştir ve Kaydet"
        )

    def _update_tree_heading_arrows(self) -> None:
        for col, title in self._tree_headings.items():
            if col == self._tree_sort_col:
                arrow = " ▼" if self._tree_sort_reverse else " ▲"
                self.comment_tree.heading(col, text=title + arrow)
            else:
                self.comment_tree.heading(col, text=title)

    def _sort_comment_tree(self, col: str) -> None:
        if self._tree_sort_col == col:
            self._tree_sort_reverse = not self._tree_sort_reverse
        else:
            self._tree_sort_col = col
            # Adet sütununda ilk tıklamada en çok geçenler üstte gelsin
            self._tree_sort_reverse = col == "count"
        self._update_tree_heading_arrows()
        self._populate_comment_tree()

    def _tree_sort_key(self, g: dict) -> tuple:
        col = self._tree_sort_col
        word_k = g["word"].lower()
        comm_k = g["comment"].lower()
        style_k = ANNOT_TYPE_LABELS.get(g["style"], g["style"]).lower()
        color_k = g["color_name"].lower()
        first_page = min(g["pages"]) if g["pages"] else 0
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

    def _populate_comment_tree(self) -> None:
        """Mevcut yorumları (kelime + yorum + tip + renk) gruplayıp listede gösterir."""
        selected_keys = {
            (
                self.comment_groups[i]["word"],
                self.comment_groups[i]["comment"],
                self.comment_groups[i]["style"],
                self.comment_groups[i]["color_name"],
            )
            for i in self.comment_tree.selection()
            if i in self.comment_groups
        }
        self.comment_tree.delete(*self.comment_tree.get_children())
        self.comment_groups = {}

        groups: Dict[tuple, dict] = {}
        for c in self.existing_comments:
            word = " ".join((c.word_text or "").split())
            comment = c.comment_text.strip()
            style_code = (c.annot_type or "highlight").strip().lower()
            color_name = color_name_from_rgb(c.color)
            key = (word.lower(), comment, style_code, color_name)
            g = groups.setdefault(
                key,
                {
                    "word": word,
                    "comment": comment,
                    "style": style_code,
                    "color_name": color_name,
                    "count": 0,
                    "pages": set(),
                },
            )
            g["count"] += 1
            g["pages"].add(c.page_number)

        for g in sorted(
            groups.values(),
            key=self._tree_sort_key,
            reverse=self._tree_sort_reverse,
        ):
            pages = sorted(g["pages"])
            pages_txt = ", ".join(str(p) for p in pages[:8]) + (" ..." if len(pages) > 8 else "")
            shown_word = g["word"] or "(yapışkan not)"
            comment_one_line = g["comment"].replace("\n", " ")
            style_label = ANNOT_TYPE_LABELS.get(g["style"], g["style"].title())
            iid = self.comment_tree.insert(
                "",
                tk.END,
                values=(shown_word, comment_one_line, style_label, g["color_name"], g["count"], pages_txt),
            )
            self.comment_groups[iid] = {
                "word": g["word"],
                "comment": g["comment"],
                "style": g["style"],
                "color_name": g["color_name"],
                "count": g["count"],
            }
            if (g["word"], g["comment"], g["style"], g["color_name"]) in selected_keys:
                self.comment_tree.selection_add(iid)

    def _on_tree_select(self, _event: object = None) -> None:
        sel = [i for i in self.comment_tree.selection() if i in self.comment_groups]
        if len(sel) == 1:
            self.new_comment_var.set(self.comment_groups[sel[0]]["comment"].replace("\n", " "))
            self.replace_style_var.set(REPLACE_STYLE_OPTIONS[0][0])
            self.replace_color_var.set(REPLACE_COLOR_OPTIONS[0])
            self._update_replace_color_swatch()
    def _refresh_lang_combo(self) -> None:
        labels: List[str] = []
        self._lang_label_to_code: Dict[str, str] = {}
        selected_label = ""
        for code, name, _ in SUPPORTED_LANGUAGES:
            installed = is_language_installed(code)
            label = f"{name} (Yüklü)" if installed else f"{name} (İndir)"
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
            self.lang_status_lbl.configure(text="✓ Yüklü", foreground="#059669")
            self.lang_status_lbl.pack(side=tk.LEFT)
        else:
            self.lang_dl_btn.configure(text="Sözlüğü İndir", state="normal")
            self.lang_dl_btn.pack(side=tk.LEFT)

    def _on_lang_selected(self, _event: object = None) -> None:
        label = self.lang_combo_var.get()
        code = self._lang_label_to_code.get(label, "en")
        self.lang_code = code
        self._update_lang_action_widget()
        self._save_settings_now()

    def _download_selected_lang(self) -> None:
        code = self.lang_code
        if is_language_installed(code):
            self._update_lang_action_widget()
            return
        self.lang_dl_btn.configure(text="İndiriliyor...", state="disabled")
        self.lang_combo.configure(state="disabled")
        self.status_var.set("Dil sözlüğü indiriliyor, lütfen bekleyin...")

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
        self.status_var.set("Dil sözlüğü indirilemedi.")
        messagebox.showerror(
            "İndirme Hatası",
            f"Dil sözlüğü indirilirken hata oluştu (internet bağlantınızı kontrol edin):\n{exc}",
        )

    def _on_lang_download_done(self, code: str, count: int) -> None:
        self.lang_combo.configure(state="readonly")
        self._refresh_lang_combo()
        lang_name = next((n for c, n, _ in SUPPORTED_LANGUAGES if c == code), code)
        self.status_var.set(f"{lang_name} sözlüğü yüklendi ({count:,} kelime ailesi hazır).")
        messagebox.showinfo(
            "Sözlük İndirildi",
            f"{lang_name} sözlüğü başarıyla indirildi ({count:,} kelime ailesi).\n"
            "Artık çevrimdışı olarak hemen kullanabilirsiniz.",
        )

    def _update_color_swatch(self, _event: object = None) -> None:
        name = self.color_var.get()
        self.color_swatch.configure(bg=COLOR_HEX.get(name, "#FFEB3B"))

    def _select_pdf(self) -> None:
        initial = self.settings.get("last_dir")
        path = filedialog.askopenfilename(
            title="PDF Dosyası Seçin",
            initialdir=initial if initial and os.path.isdir(initial) else None,
            filetypes=[("PDF Dosyaları", "*.pdf"), ("Tüm Dosyalar", "*.*")],
        )
        if not path:
            return
        self.settings["last_dir"] = str(Path(path).parent)
        self._save_settings_now()
        self.pdf_path_var.set(path)
        self.rescan_btn.configure(state="normal")
        self._scan_current_pdf()

    def _scan_current_pdf(self, autofill: bool = True) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            return
        # Bekleyen (henüz PDF'e yazılmamış) işlemler varsa onları da içeren güncel dosyayı tara
        pending_entry = self.pending_saves.get(os.path.abspath(pdf_path))
        scan_path = pending_entry.get("tmp") if pending_entry else pdf_path
        if not scan_path or not os.path.isfile(scan_path):
            scan_path = pdf_path
        try:
            self.existing_comments = scan_existing_comments(scan_path)
        except Exception as exc:
            self.existing_comments = []
            self.existing_combo.configure(values=[], state="disabled")
            self.existing_status_var.set(f"Yorumlar taranırken hata oluştu: {exc}")
            self._populate_comment_tree()
            return

        self._populate_comment_tree()

        if not self.existing_comments:
            self.existing_combo.configure(values=[], state="disabled")
            self.existing_combo_var.set("")
            self.existing_status_var.set(
                "Bu PDF'te mevcut yorum bulunamadı. Aşağıdan kelime ve yorumu manuel girebilirsiniz."
            )
            if autofill:
                self.status_var.set("PDF yüklendi. Kelime ve yorum bilgilerini girip işlemi başlatabilirsiniz.")
            return

        labels = [c.display_label() for c in self.existing_comments]
        self.existing_combo.configure(values=labels, state="readonly")
        self.existing_status_var.set(
            f"PDF içinde {len(self.existing_comments)} mevcut yorum bulundu. "
            "Seçtiğiniz yorumun kelimesi ve metni aşağıya otomatik doldurulur."
        )
        if autofill:
            self.existing_combo.current(0)
            self._on_existing_selected()
            self.status_var.set(
                f"PDF yüklendi ve {len(self.existing_comments)} mevcut yorum bulundu."
            )

    def _on_existing_selected(self, _event: object = None) -> None:
        idx = self.existing_combo.current()
        if idx < 0 or idx >= len(self.existing_comments):
            return
        chosen = self.existing_comments[idx]
        if chosen.word_text:
            self.word_var.set(chosen.word_text)
        self.comment_text.delete("1.0", tk.END)
        self.comment_text.insert("1.0", chosen.comment_text)
        if chosen.author:
            self.author_var.set(chosen.author)

    def _validate_inputs(self, require_comment: bool = True) -> Optional[tuple]:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            messagebox.showwarning("Eksik Bilgi", "Lütfen geçerli bir PDF dosyası seçin.")
            return None

        word = self.word_var.get().strip()
        if not word:
            messagebox.showwarning("Eksik Bilgi", "Lütfen aranacak kelimeyi veya ifadeyi girin.")
            return None

        comment = self.comment_text.get("1.0", tk.END).strip()
        if require_comment and not comment:
            messagebox.showwarning("Eksik Bilgi", "Lütfen eklenecek yorum metnini girin.")
            return None

        return pdf_path, word, comment

    def _set_busy(self, busy: bool, message: Optional[str] = None) -> None:
        state = "disabled" if busy else "normal"
        self.preview_btn.configure(state=state)
        self.apply_btn.configure(state=state)
        self.replace_btn.configure(state=state)
        if message is not None:
            self.status_var.set(message)
        self.configure(cursor="watch" if busy else "")

    def _preview(self) -> None:
        validated = self._validate_inputs(require_comment=False)
        if not validated:
            return
        pdf_path, word, _ = validated
        case_sensitive = self.case_sensitive_var.get()
        whole_word = self.whole_word_var.get()
        prefix_match = self.prefix_match_var.get()
        include_family = self.word_family_var.get()
        family_lang = self.lang_code
        if include_family and not is_language_installed(family_lang):
            messagebox.showinfo(
                "Sözlük Yüklü Değil",
                "Seçili dilin sözlüğü henüz indirilmedi. Sağdaki 'Sözlüğü İndir' butonuna "
                "tıklayıp tek seferde indirebilirsiniz.",
            )
            return
        self._set_busy(True, f'"{word}" aranıyor, lütfen bekleyin...')

        def worker() -> None:
            try:
                total, per_page, fam_hits = preview_matches_with_family(
                    pdf_path,
                    word,
                    case_sensitive=case_sensitive,
                    whole_word=whole_word,
                    prefix_match=prefix_match,
                    include_word_family=include_family,
                    word_family_lang=family_lang,
                )
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_preview_error(e))
                return
            self.after(0, lambda: self._on_preview_done(word, total, per_page, fam_hits))

        threading.Thread(target=worker, daemon=True).start()

    def _on_preview_error(self, exc: Exception) -> None:
        self._set_busy(False, "Arama sırasında hata oluştu.")
        messagebox.showerror("Hata", f"PDF taranırken bir hata oluştu:\n{exc}")

    def _on_preview_done(
        self, word: str, total: int, per_page: list, fam_hits: Optional[dict] = None
    ) -> None:
        self._set_busy(False)
        if total == 0:
            self.status_var.set(
                f'"{word}" için hiçbir sayfada eşleşme bulunamadı. '
                "('Sadece tam kelime eşleşmesi' seçeneğini kapatmayı deneyebilirsiniz.)"
            )
            return

        page_list = ", ".join(f"S.{p} ({c})" for p, c in per_page[:15])
        if len(per_page) > 15:
            page_list += f" ... (+{len(per_page) - 15} sayfa daha)"

        msg = f'"{word}" için toplam {total} eşleşme bulundu ({len(per_page)} sayfada): {page_list}'
        if fam_hits:
            fam_str = ", ".join(
                f"{form} ({pos}) ×{cnt}" for form, (pos, cnt) in sorted(fam_hits.items())[:10]
            )
            if len(fam_hits) > 10:
                fam_str += f" ... (+{len(fam_hits) - 10} türev)"
            msg += f"\nBulunan kelime ailesi türevleri: {fam_str}"
        self.status_var.set(msg)

    def _get_selected_style_code(self) -> str:
        selected_label = self.style_var.get()
        for label, code in STYLE_OPTIONS:
            if label == selected_label:
                return code
        return ANNOT_TYPE_HIGHLIGHT

    def _apply_and_save(self) -> None:
        validated = self._validate_inputs(require_comment=True)
        if not validated:
            return
        pdf_path, word, comment = validated
        abs_target = os.path.abspath(pdf_path)

        # Aynı PDF için bekleyen bir geçici dosya varsa önceki eklenen yorumların üstüne ekle
        pending_entry = self.pending_saves.get(abs_target)
        source_pdf = pending_entry.get("tmp") if pending_entry else pdf_path
        if not source_pdf or not os.path.isfile(source_pdf):
            source_pdf = pdf_path

        style_code = self._get_selected_style_code()
        color_rgb = COMMENT_COLORS.get(self.color_var.get(), COMMENT_COLORS["Sarı"])
        author = self.author_var.get().strip()
        case_sensitive = self.case_sensitive_var.get()
        whole_word = self.whole_word_var.get()
        prefix_match = self.prefix_match_var.get()
        include_family = self.word_family_var.get()
        family_lang = self.lang_code
        if include_family and not is_language_installed(family_lang):
            messagebox.showinfo(
                "Sözlük Yüklü Değil",
                "Seçili dilin sözlüğü henüz indirilmedi. Sağdaki 'Sözlüğü İndir' butonuna "
                "tıklayıp tek seferde indirebilirsiniz.",
            )
            return
        skip_duplicates = self.skip_duplicates_var.get()

        self._set_busy(True, "Yorumlar ekleniyor, lütfen bekleyin...")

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
        }

        def worker() -> None:
            try:
                summary = apply_comments_to_pdf(
                    input_pdf=source_pdf,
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
                )
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_apply_error(e))
                return
            self.after(0, lambda: self._on_apply_done(pdf_path, word, summary, op))

        threading.Thread(target=worker, daemon=True).start()

    def _get_replace_style_code(self) -> Optional[str]:
        selected_label = self.replace_style_var.get()
        for label, code in REPLACE_STYLE_OPTIONS:
            if label == selected_label:
                return code
        return None

    def _get_replace_color_rgb(self) -> Optional[List[float]]:
        name = self.replace_color_var.get()
        if name in COMMENT_COLORS:
            return list(COMMENT_COLORS[name])
        return None

    def _replace_comments(self) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path):
            messagebox.showwarning("Eksik Bilgi", "Lütfen geçerli bir PDF dosyası seçin.")
            return
        selected = [self.comment_groups[i] for i in self.comment_tree.selection() if i in self.comment_groups]
        if not selected:
            messagebox.showwarning("Eksik Bilgi", "Listeden işlem yapmak istediğiniz kelime(ler)i seçin.")
            return

        is_delete = self.replace_delete_var.get()
        replace_all = self.replace_all_same_var.get()
        items: List[dict] = []
        seen = set()

        if is_delete:
            total_to_del = sum(g["count"] for g in selected)
            confirm = messagebox.askyesno(
                "Yorumları Sil",
                f"Seçili {len(selected)} satıra ait yorumlar (yaklaşık {total_to_del} adet) "
                "PDF'ten kalıcı olarak silinecek.\n\nDevam edilsin mi?",
            )
            if not confirm:
                return
            for g in selected:
                word = None if replace_all else (g["word"] or None)
                old_style = None if replace_all else g["style"]
                key = ("DEL", g["comment"], word, old_style)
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
                    }
                )
        else:
            new_text = self.new_comment_var.get().strip()
            new_style = self._get_replace_style_code()
            new_color_name = self.replace_color_var.get()
            new_color = self._get_replace_color_rgb()
            if not new_text and not new_style and not new_color:
                messagebox.showwarning(
                    "Eksik Bilgi",
                    "Yeni yorum metni yazın veya yeni bir yorum tipi / renk seçin.",
                )
                return

            for g in selected:
                effective_new_text = new_text or g["comment"].strip()
                text_changes = g["comment"].strip() != effective_new_text
                style_changes = bool(new_style and new_style != g["style"])
                color_changes = bool(new_color and new_color_name != g["color_name"])
                if not text_changes and not style_changes and not color_changes:
                    continue
                word = None if replace_all else (g["word"] or None)
                old_style = None if replace_all else g["style"]
                key = (g["comment"], word, old_style, new_style, new_color_name)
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
                    }
                )
            if not items:
                messagebox.showwarning(
                    "Eksik Bilgi",
                    "Yeni metin, tip ve renk mevcut durumla aynı; değiştirilecek bir şey yok.",
                )
                return

        abs_target = os.path.abspath(pdf_path)
        pending_entry = self.pending_saves.get(abs_target)
        source_pdf = pending_entry.get("tmp") if pending_entry else pdf_path
        if not source_pdf or not os.path.isfile(source_pdf):
            source_pdf = pdf_path

        op = {"kind": "replace", "delete": is_delete, "items": items, "case_sensitive": False}
        label = ", ".join(f'"{g["word"] or "yapışkan not"}"' for g in selected[:3])
        self._set_busy(
            True,
            "Seçili yorumlar siliniyor, lütfen bekleyin..."
            if is_delete
            else "Yorumlar değiştiriliyor, lütfen bekleyin...",
        )

        def worker() -> None:
            try:
                summary = replace_comments_batch(
                    input_pdf=source_pdf,
                    output_pdf=pdf_path,
                    items=items,
                    case_sensitive=False,
                    defer_if_locked=True,
                )
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_apply_error(e))
                return
            self.after(0, lambda: self._on_apply_done(pdf_path, label, summary, op))

        threading.Thread(target=worker, daemon=True).start()

    def _on_apply_error(self, exc: Exception) -> None:
        self._set_busy(False, "İşlem sırasında hata oluştu.")
        messagebox.showerror("Hata", f"İşlem sırasında bir hata oluştu:\n{exc}")

    def _on_apply_done(self, output_path: str, word: str, summary: object, op: dict) -> None:
        self._set_busy(False)
        # Listeyi güncel duruma getir (bekleyen kayıt güncellendikten sonra, bu fonksiyon bitince)
        if os.path.abspath(self.pdf_path_var.get().strip() or ".") == os.path.abspath(output_path):
            self.after(150, lambda: self._scan_current_pdf(autofill=False))
        self.last_output_path = output_path
        self.open_result_btn.configure(state="normal")
        abs_target = os.path.abspath(output_path)

        is_replace = op.get("kind") == "replace"

        # Yeni yorum eklenmediyse / değişmediyse bekleyen kayıtlara DOKUNMA
        if summary.added_count == 0:
            if is_replace:
                if summary.total_matches == 0:
                    msg = f'Metni "{word}" olan yorum bulunamadı; dosya değiştirilmedi.'
                else:
                    msg = "Bulunan yorumlar zaten yeni metne sahip; değiştirilecek bir şey yok."
            elif summary.total_matches == 0:
                msg = f'"{word}" kelimesi PDF içinde bulunamadı; dosya değiştirilmedi.'
            else:
                msg = (
                    f"{summary.total_matches} eşleşmenin hepsinde bu yorum zaten var; "
                    "yeni yorum eklenmedi."
                )
            self.status_var.set(msg)
            messagebox.showinfo("Sonuç", msg)
            return

        # Eski bekleyen kayıt varsa işlemleri koru, eski geçici dosyayı temizle (yenisi onu içeriyor)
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
            pages_str += f" ... (+{len(summary.pages_affected) - 20} sayfa)"

        if is_replace:
            detail = (
                f"{summary.added_count} yorum silindi"
                if op.get("delete")
                else f"{summary.added_count} yorum değiştirildi"
            )
        else:
            detail = (
                f"Toplam {summary.total_matches} eşleşme bulundu: "
                f"{summary.added_count} yeni yorum eklendi"
            )
        if summary.skipped_duplicates:
            detail += f", {summary.skipped_duplicates} mevcut yorum tekrar eklenmedi"
        if pages_str:
            detail += f" (Sayfalar: {pages_str})."
        else:
            detail += "."

        if summary.pending_tmp_path:
            # PDF şu an açık: kapatıldığı anda otomatik üzerine yazılacak
            self.pending_saves[abs_target] = {
                "tmp": summary.pending_tmp_path,
                "sig": old_entry.get("sig") if old_entry else file_signature(abs_target),
                "ops": (old_entry.get("ops", []) if old_entry else []) + [op],
            }
            save_pending(self.pending_saves)
            self._schedule_pending_poll()
            self.status_var.set(
                f"HAZIR (Beklemede): {detail}\n"
                "PDF şu an açık — PDF'i kapattığınız anda otomatik olarak üzerine kaydedilecek, "
                "tekrar açtığınızda tüm yorumlar yüklenmiş olacak."
            )
            messagebox.showinfo(
                "Yorumlar Hazır (PDF Kapatılınca Kaydedilecek)",
                f"{detail}\n\n"
                "PDF dosyanız şu an açık olduğu için programınızı kapatmadım.\n"
                "PDF'i kapattığınız anda yorumlar otomatik olarak dosyaya kaydedilecek; "
                "tekrar açtığınızda hepsi yüklenmiş olacak.\n\n"
                "Bu uygulamayı PDF'ten önce kapatsanız bile işlemler hatırlanır; "
                "uygulamayı bir sonraki açışınızda (PDF kapalıysa) otomatik eklenir.",
            )
        else:
            self.status_var.set(f"Tamamlandı! {detail}\nKaydedildi: {output_path}")
            messagebox.showinfo("Başarılı", f"Tamamlandı! {detail}")

    def _schedule_pending_poll(self) -> None:
        if self._poll_job is None and self.pending_saves:
            self._poll_job = self.after(500, self._poll_pending_saves)

    def _poll_pending_saves(self) -> None:
        """Bekleyen kayıtları arka planda dener (büyük PDF'lerde arayüz donmasın)."""
        self._poll_job = None
        if self._polling or not self.pending_saves:
            return
        self._polling = True
        snapshot = dict(self.pending_saves)

        def worker() -> None:
            results = {t: finalize_entry(t, e) for t, e in snapshot.items()}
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
                # Kalıcı hata: sonsuz denemeyi bırak, kaydı temizle
                entry = self.pending_saves.pop(target_path, None)
                if entry and entry.get("tmp") and os.path.exists(entry["tmp"]):
                    try:
                        os.remove(entry["tmp"])
                    except OSError:
                        pass
                self.status_var.set(
                    f"Bekleyen yorumlar {Path(target_path).name} dosyasına yazılamadı (dosya bozuk veya erişilemiyor)."
                )
        save_pending(self.pending_saves)

        if applied:
            names = ", ".join(Path(p).name for p in applied)
            self.status_var.set(
                f"OTOMATİK KAYDEDİLDİ! ({names}) — bekleyen tüm yorumlar dosyaya yazıldı. "
                "Şimdi PDF'i açabilirsiniz."
            )
            self.last_output_path = applied[-1]
            self.open_result_btn.configure(state="normal")

        if self.pending_saves:
            self._poll_job = self.after(700, self._poll_pending_saves)

    def _restore_settings(self) -> None:
        """Son kullanılan renk, yorum tipi, yazar ve seçenekleri geri yükler; sonra değişiklikleri izler."""
        s = self.settings
        if s.get("color") in COMMENT_COLORS:
            self.color_var.set(s["color"])
        if s.get("style") in [label for label, _ in STYLE_OPTIONS]:
            self.style_var.set(s["style"])
        if isinstance(s.get("author"), str) and s["author"].strip():
            self.author_var.set(s["author"])
        for key, var in (
            ("whole_word", self.whole_word_var),
            ("prefix_match", self.prefix_match_var),
            ("word_family", self.word_family_var),
            ("case_sensitive", self.case_sensitive_var),
            ("skip_duplicates", self.skip_duplicates_var),
        ):
            if isinstance(s.get(key), bool):
                var.set(s[key])
        if isinstance(s.get("word_family_lang"), str) and any(
            c == s["word_family_lang"] for c, _, _ in SUPPORTED_LANGUAGES
        ):
            self.lang_code = s["word_family_lang"]
            self._refresh_lang_combo()
        self._update_color_swatch()

        for var in (
            self.color_var,
            self.style_var,
            self.author_var,
            self.whole_word_var,
            self.prefix_match_var,
            self.word_family_var,
            self.case_sensitive_var,
            self.skip_duplicates_var,
        ):
            var.trace_add("write", lambda *_: self._save_settings_now())
        self._settings_ready = True

    def _save_settings_now(self) -> None:
        if not getattr(self, "_settings_ready", False):
            return  # Geri yükleme bitmeden mevcut ayarları ezme
        self.settings.update(
            {
                "color": self.color_var.get(),
                "style": self.style_var.get(),
                "author": self.author_var.get(),
                "whole_word": self.whole_word_var.get(),
                "prefix_match": self.prefix_match_var.get(),
                "word_family": self.word_family_var.get(),
                "word_family_lang": self.lang_code,
                "case_sensitive": self.case_sensitive_var.get(),
                "skip_duplicates": self.skip_duplicates_var.get(),
            }
        )
        save_settings(self.settings)

    def _on_close(self) -> None:
        self._save_settings_now()
        # Bekleyen işlemler diskte saklanır; bir sonraki açılışta otomatik devam eder
        save_pending(self.pending_saves)
        if self.pending_saves:
            messagebox.showinfo(
                "Bekleyen Yorumlar Saklanıyor",
                "Henüz dosyaya yazılmamış yorumlar hatırlanacak.\n\n"
                "PDF'i kapattıktan sonra bu uygulamayı tekrar açtığınızda "
                "otomatik olarak PDF'e eklenecek.",
            )
        self.destroy()

    def _open_last_output(self) -> None:
        if self.last_output_path and os.path.isfile(self.last_output_path):
            os.startfile(self.last_output_path)


def main() -> None:
    app = PdfBatchCommentApp()
    app.mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
