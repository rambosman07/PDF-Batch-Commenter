# -*- mode: python ; coding: utf-8 -*-
import os

project_dir = os.path.abspath(SPECPATH)

a = Analysis(
    [os.path.join(project_dir, "app.py")],
    pathex=[project_dir],
    binaries=[],
    datas=[
        (os.path.join(project_dir, "word_families.json.gz"), "."),
        (os.path.join(project_dir, "synset_links.json.gz"), "."),
        (os.path.join(project_dir, "app_icon.ico"), "."),
        (os.path.join(project_dir, "app_icon.png"), "."),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "nltk",
        "onnxruntime",
        "numpy",
        "networkx",
        "pymupdf4llm",
        "pymupdf_layout",
        "tabulate",
        "pytest",
        "unittest",
        "pydoc",
        "doctest",
    ],
    noarchive=False,
    optimize=1,
)

# PyMuPDF 2.2 ile gelen ve kullanmadigimiz ~42 MB'lik ONNX yapay zeka modelleri ve .lib dosyalarini cikar
def _keep_entry(entry):
    name = entry[0].lower()
    if name.endswith((".onnx", ".lib", ".a", ".pdb")):
        return False
    return True

a.datas = [d for d in a.datas if _keep_entry(d)]
a.binaries = [b for b in a.binaries if _keep_entry(b)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PDF-Batch-Commenter",
    icon=os.path.join(project_dir, "app_icon.ico"),
    version=os.path.join(project_dir, "version_info.txt"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
