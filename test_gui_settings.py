"""Arayuzun ayarlari ve EN/TR dil secimini hatirladigini dogrular."""
import os
import sys
import tempfile

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

tmp = tempfile.mkdtemp()
os.environ["PDF_TOPLU_YORUM_SETTINGS"] = os.path.join(tmp, "settings.json")
os.environ["PDF_TOPLU_YORUM_STORE"] = os.path.join(tmp, "pending.json")

import app  # noqa: E402

# Varsayilan acilis dili Ingilizce (EN) ve kelime ailesi varsayilan ACIK
a = app.PdfBatchCommentApp()
assert a.ui_lang == "en", a.ui_lang
assert a.word_family_var.get() is True
assert a.selected_color_key == "Sarı"
assert a.title() == "PDF Batch Commenter"
assert a.color_var.get() == "Yellow", a.color_var.get()

a.color_var.set("Orange")
a._on_color_selected()
a.match_mode_var.set("Exact word only")
a._on_match_mode_selected()
a.author_var.set("Hasan O")
a._switch_ui_lang("tr")
assert a.title() == "PDF Toplu Yorum"
assert a.color_var.get() == "Turuncu", a.color_var.get()
a.update_idletasks()
a._on_close()

b = app.PdfBatchCommentApp()
assert b.ui_lang == "tr", b.ui_lang
assert b.title() == "PDF Toplu Yorum"
assert b.selected_color_key == "Turuncu", b.selected_color_key
assert b.color_var.get() == "Turuncu", b.color_var.get()
assert b.selected_match_mode == "exact", b.selected_match_mode
assert b._match_mode_flags() == (True, False)
assert b.author_var.get() == "Hasan O"
b._switch_ui_lang("en")
assert b.color_var.get() == "Orange", b.color_var.get()

# 3 seviyeli agac testi: approximate, Approximate, app-roximate, approximately ayri alt basliklar olmali
from pdf_engine import ExistingComment, COMMENT_COLORS  # noqa: E402
b.existing_comments = [
    ExistingComment(0, 1, "approximate", "Yaklaşık", "H", "Highlight", COMMENT_COLORS["Turuncu"], "approximate", (10, 10, 50, 20)),
    ExistingComment(1, 2, "approximate", "Yaklaşık", "H", "Highlight", COMMENT_COLORS["Turuncu"], "approximate", (10, 10, 50, 20)),
    ExistingComment(2, 3, "approximate", "Yaklaşık", "H", "Highlight", COMMENT_COLORS["Turuncu"], "Approximate", (10, 10, 50, 20)),
    ExistingComment(3, 4, "approximate", "Yaklaşık", "H", "Highlight", COMMENT_COLORS["Turuncu"], "app-roximate", (10, 10, 50, 20)),
    ExistingComment(4, 5, "approximately", "Yaklaşık", "H", "Highlight", COMMENT_COLORS["Turuncu"], "approximately", (10, 10, 55, 20)),
    ExistingComment(5, 6, "f approximately", "Yaklaşık", "H", "Highlight", COMMENT_COLORS["Turuncu"], "f approximately", (10, 10, 60, 20)),
]
b._populate_comment_tree()
top_nodes = b.comment_tree.get_children("")
assert len(top_nodes) == 1, f"1 ana grup bekleniyordu, bulunan: {len(top_nodes)}"
assert b.comment_tree.item(top_nodes[0], "text") == "approximate"
lvl2 = b.comment_tree.get_children(top_nodes[0])
lvl2_texts = [b.comment_tree.item(n, "text") for n in lvl2]
assert len(lvl2) == 5, f"5 ayri yazilis bekleniyordu, bulunan: {lvl2_texts}"
assert lvl2_texts == ["approximate", "Approximate", "approximately", "app-roximate", "f approximately"], lvl2_texts
# 3. seviye tembel (lazy) yukleme: acilinca approximate altinda 2, Approximate altinda 1 gecis olmali
for node in lvl2:
    b._ensure_children_loaded(node)
assert len(b.comment_tree.get_children(lvl2[0])) == 2
assert len(b.comment_tree.get_children(lvl2[1])) == 1
assert len(b.comment_tree.get_children(lvl2[3])) == 1
assert len(b.comment_tree.get_children(lvl2[4])) == 1
# Secim ozeti ve mevcut renk kutucugu guncellenmeli
b.comment_tree.selection_set(top_nodes[0])
b._on_tree_select()
assert "6" in b.sel_summary_var.get(), b.sel_summary_var.get()
assert b.replace_color_swatch.cget("bg") == app.COLOR_HEX["Turuncu"], b.replace_color_swatch.cget("bg")

# Tirnak isaretli kelimeler alfabetik olarak dogru yerde siralanmali ("glitches" -> G, "yield" -> Y)
b.existing_comments = [
    ExistingComment(0, 1, "yield", "Sağlamak", "H", "Highlight", COMMENT_COLORS["Sarı"], "yield", (10, 10, 40, 20), "Yield"),
    ExistingComment(1, 2, "yields", "Sağlamak", "H", "Highlight", COMMENT_COLORS["Sarı"], "yields", (10, 10, 45, 20), "Yield"),
    ExistingComment(0, 1, "“glitches”", "Hatalar", "H", "Underline", COMMENT_COLORS["Mavi"], "“glitches”", (10, 30, 60, 40), ""),
]
b._populate_comment_tree()
ordered = [b.comment_tree.item(n, "text") for n in b.comment_tree.get_children("")]
# Ana baslik birebir aranan "Yield" olmali, altinda "yield" ve "yields" bulunmali
assert ordered == ["“glitches”", "Yield"], ordered
yield_node = b.comment_tree.get_children("")[1]
yield_kids = [b.comment_tree.item(n, "text") for n in b.comment_tree.get_children(yield_node)]
assert yield_kids == ["yield", "yields"], yield_kids

# Canli "zaten yorum var" uyarisi testi
b.word_var.set("yield")
assert "2" in b.word_exists_var.get() and "Sağlamak" in b.word_exists_var.get(), b.word_exists_var.get()
b.word_var.set("nonexistentword")
assert b.word_exists_var.get() == ""

# Hizli tip ve renk filtresi testi
b.filter_style_code = "underline"
b._populate_comment_tree()
assert [b.comment_tree.item(n, "text") for n in b.comment_tree.get_children("")] == ["“glitches”"]
b.filter_style_code = None
b.filter_color_key = "Sarı"
b._populate_comment_tree()
assert [b.comment_tree.item(n, "text") for n in b.comment_tree.get_children("")] == ["Yield"]
b.filter_color_key = None

# Geri Al (Undo) testi
import pymupdf  # noqa: E402
from pdf_engine import apply_comments_to_pdf, scan_existing_comments  # noqa: E402
undo_pdf = os.path.join(tmp, "undo_test.pdf")
d = pymupdf.open()
d.new_page().insert_text((72, 72), "Oscillatory motion.", fontsize=12)
d.save(undo_pdf)
d.close()
b.pdf_path_var.set(undo_pdf)
snap = b._create_undo_snapshot(undo_pdf)
apply_comments_to_pdf(undo_pdf, undo_pdf, "Oscillatory", "Salınım")
assert len(scan_existing_comments(undo_pdf)) == 1
b._push_undo_snapshot(os.path.abspath(undo_pdf), snap, [])
assert str(b.btn_undo.cget("state")) == "normal"
b._undo_last_action()
assert len(scan_existing_comments(undo_pdf)) == 0
assert str(b.btn_undo.cget("state")) == "disabled"

# Ayni sayfada 2 gecis etiketi (#1, #2) + cumle baglami + (Mevcut)/(Current) secici + disari aktarma testi
b.existing_comments = [
    ExistingComment(0, 1, "yield", "Sağlamak", "H", "Highlight", COMMENT_COLORS["Turuncu"], "yield", (72, 80, 105, 94), "yield"),
    ExistingComment(0, 1, "yield", "Sağlamak", "H", "Highlight", COMMENT_COLORS["Turuncu"], "yield", (72, 150, 105, 164), "yield"),
]
b._populate_comment_tree()
assert b.replace_style_var.get() == "Select a row...", b.replace_style_var.get()
assert str(b.replace_style_combo.cget("state")) == "disabled"
assert len(b._visible_export_rows) == 1 and b._visible_export_rows[0]["word"] == "yield"
top_y = b.comment_tree.get_children("")[0]
b._ensure_children_loaded(top_y)
kids_y = b.comment_tree.get_children(top_y)
pos_val = b.comment_tree.item(top_y, "values")[0]
assert pos_val == "(verb)", pos_val
page_vals = [b.comment_tree.item(k, "values")[5] for k in kids_y]
assert page_vals == ["P.1 (#1)", "P.1 (#2)"], page_vals

# Yorum Ekle sekmesinde canli sozluk turu rozeti (acikken gosterir, kapaliyken gizler)
b.word_var.set("approximately")
assert b.word_pos_var.get() == "(adverb)", b.word_pos_var.get()
b.word_var.set("app-roximate")
assert b.word_pos_var.get() == "(verb)", b.word_pos_var.get()
b.word_var.set("student's")
assert b.word_pos_var.get() == "(noun)", b.word_pos_var.get()
b.word_var.set("xyzfoobar")
assert b.word_pos_var.get() == "(?)", b.word_pos_var.get()
b.word_family_var.set(False)
assert b.word_pos_var.get() == "", b.word_pos_var.get()
b.word_family_var.set(True)
assert b.word_pos_var.get() == "(?)", b.word_pos_var.get()

# Duzenle sekmesinde "Kelime turlerini goster" kutucugu Tur sutununu acip kapatmali
assert b.show_pos_col_var.get() is False
assert "pos" not in tuple(b.comment_tree.cget("displaycolumns")), b.comment_tree.cget("displaycolumns")
b.show_pos_col_var.set(True)
assert "pos" in tuple(b.comment_tree.cget("displaycolumns")), b.comment_tree.cget("displaycolumns")
b.show_pos_col_var.set(False)
assert "pos" not in tuple(b.comment_tree.cget("displaycolumns")), b.comment_tree.cget("displaycolumns")
b.show_pos_col_var.set(True)

# Ana satirda (Current) etiketi ve 1/2 -> 2/2 gezinme testi
b.comment_tree.selection_set(top_y)
b._on_tree_select()
assert b.replace_style_var.get() == "Highlight Comment (Current)", b.replace_style_var.get()
assert b.replace_color_var.get() == "Orange (Current)", b.replace_color_var.get()
assert b.replace_color_swatch.cget("bg") == app.COLOR_HEX["Turuncu"]
assert len(b._ctx_occurrences) == 2 and b.ctx_idx_var.get() == "1/2", (b._ctx_occurrences, b.ctx_idx_var.get())
b._step_context(1)
assert b.ctx_idx_var.get() == "2/2", b.ctx_idx_var.get()

# 3. seviye tekil satirda da oklar kardes gecisler arasinda calismali ve secimi kaydirmali
b.comment_tree.selection_set(kids_y[0])
b._on_tree_select()
assert b.ctx_idx_var.get() == "1/2" and str(b.btn_ctx_next.cget("state")) == "normal"
b._step_context(1)
assert b.ctx_idx_var.get() == "2/2"
assert b.comment_tree.selection() == (kids_y[1],), b.comment_tree.selection()

# Turkce dilde (Mevcut) etiketi ve Turkce POS sutunu ((fiil)) + canli rozet ((zarf))
b._switch_ui_lang("tr")
top_y2 = b.comment_tree.get_children("")[0]
assert b.comment_tree.item(top_y2, "values")[0] == "(fiil)", b.comment_tree.item(top_y2, "values")
b.word_var.set("approximately")
assert b.word_pos_var.get() == "(zarf)", b.word_pos_var.get()
b.comment_tree.selection_set(top_y2)
b._on_tree_select()
assert b.replace_style_var.get() == "Vurgulu Yorum (Mevcut)", b.replace_style_var.get()
assert b.replace_color_var.get() == "Turuncu (Mevcut)", b.replace_color_var.get()

# Hayalet (placeholder) yazi + kismi sayfa yenileme (partial_pages) testi (otomatik doldurma KAPALI)
assert not hasattr(b, "existing_frame")
b.word_var.set("")
b.comment_text.delete("1.0", "end")
b._on_scan_done(
    [
        ExistingComment(0, 1, "precise", "Kesinleşmek", "H", "Highlight", COMMENT_COLORS["Turuncu"], "precise", (10, 10, 50, 20), "precise"),
        ExistingComment(1, 2, "precise", "Kesinleşmek", "H", "Highlight", COMMENT_COLORS["Turuncu"], "precise", (10, 10, 50, 20), "precise"),
        ExistingComment(2, 3, "yield", "Sağlamak", "H", "Highlight", COMMENT_COLORS["Sarı"], "yield", (10, 10, 40, 20), "yield"),
    ],
    show_progress=True,
    scanned_path=os.path.abspath(undo_pdf),
)
assert b.word_var.get() == "" and b.comment_text.get("1.0", "end-1c") == ""
assert len(b.existing_comments) == 3
# Sayfa 0 ve 1'deki "precise" silindiginde yalnizca [0, 1] taranip birlestirilmeli (sayfa 2 korunmali)
b._on_scan_done([], show_progress=False, partial_pages=[0, 1])
assert len(b.existing_comments) == 1 and b.existing_comments[0].word_text == "yield"

# "Bir daha gosterme" ayari acikken bekleyen silme uyarisi bloklamadan gecmeli
b.settings["hide_pending_delete_warning"] = True
b._show_dont_show_dialog("Test", "Msg", "hide_pending_delete_warning")

b.update_idletasks()
b._on_close()
print("[OK] Tum arayuz, kaynak ana baslik, filtre, canli uyari, Geri Al, baglam, (Mevcut), bekleyen uyari ve CSV testleri gecti.")
