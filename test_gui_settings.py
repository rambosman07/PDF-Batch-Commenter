"""Arayuzun ayarlari hatirladigini dogrular (renk Turuncu secilip kapatilip acilinca Turuncu gelmeli)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

tmp = tempfile.mkdtemp()
os.environ["PDF_TOPLU_YORUM_SETTINGS"] = os.path.join(tmp, "settings.json")
os.environ["PDF_TOPLU_YORUM_STORE"] = os.path.join(tmp, "pending.json")

import app  # noqa: E402

a = app.PdfBatchCommentApp()
assert a.color_var.get() == "Sarı"
a.color_var.set("Turuncu")
a.prefix_match_var.set(False)
a.author_var.set("Hasan O")
a.update_idletasks()
a._on_close()

b = app.PdfBatchCommentApp()
assert b.color_var.get() == "Turuncu", b.color_var.get()
assert b.prefix_match_var.get() is False
assert b.author_var.get() == "Hasan O"
b.update_idletasks()
b.destroy()
print("[OK] Arayuz ayarlari (renk vb.) kapanip acilinca hatirlaniyor.")
