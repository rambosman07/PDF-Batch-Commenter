"""
pdf_engine.py için otomatik doğrulama testleri.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile

import pymupdf

from pdf_engine import (
    ANNOT_TYPE_HIGHLIGHT,
    ANNOT_TYPE_STICKY_NOTE,
    ANNOT_TYPE_UNDERLINE,
    COMMENT_COLORS,
    PdfEncryptedError,
    PdfReadOnlyError,
    _collect_matches_parallel,
    apply_comments_to_pdf,
    choose_worker_count,
    color_name_from_rgb,
    replace_comments_batch,
    replace_comments_in_pdf,
    preview_matches,
    scan_existing_comments,
)


def create_sample_pdf(path: str) -> None:
    doc = pymupdf.open()
    arial_path = r"C:\Windows\Fonts\arial.ttf"
    pages_text = [
        "Sayfa 1: Sözleşme metninde İstanbul ve istanbul kelimeleri geçiyor. İstanbuldan ayrı yazılmalı.",
        "Sayfa 2: Burada da istanbul kelimesi var. Ayrıca yapay zeka kavramını test edelim.",
        "Sayfa 3: Bu sayfada aranan kelime yok, sadece farklı metinler bulunuyor.",
        "Sayfa 4: İSTANBUL, istanbul! ve tekrar yapay zeka ifadesi burada.",
    ]
    for text in pages_text:
        page = doc.new_page()
        page.insert_font(fontname="trfont", fontfile=arial_path)
        page.insert_text((72, 72), text, fontname="trfont", fontsize=12)

    # Sayfa 5: Satir sonu tire ile bolunmus kelimeler (al-\ni ve intro-\nduction)
    page5 = doc.new_page()
    page5.insert_font(fontname="trfont", fontfile=arial_path)
    page5.insert_text((72, 72), "Bu satirin sonunda kelime bolunuyor al-", fontname="trfont", fontsize=12)
    page5.insert_text((72, 92), "i olarak devam ediyor ve intro-", fontname="trfont", fontsize=12)
    page5.insert_text((72, 112), "duction da bolunmus durumda.", fontname="trfont", fontsize=12)

    # Sayfa 1'deki ilk "İstanbul" kelimesine Adobe Acrobat benzeri mevcut bir yorum ekle
    first_page = doc[0]
    rects = first_page.search_for("İstanbul")
    assert rects, "Örnek PDF içinde İstanbul bulunamadı"
    annot = first_page.add_highlight_annot(rects[0])
    annot.set_info(content="Bu şehir adı kontrol edilecek", title="Hasan")
    annot.set_colors(stroke=COMMENT_COLORS["Sarı"])
    annot.update()

    doc.save(path)
    doc.close()


def run_tests() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        src_pdf = os.path.join(tmpdir, "ornek.pdf")
        out_pdf = os.path.join(tmpdir, "ornek_yorumlu.pdf")
        out_underline = os.path.join(tmpdir, "ornek_alti_cizili.pdf")
        out_sticky = os.path.join(tmpdir, "ornek_not.pdf")

        create_sample_pdf(src_pdf)

        # 1. Mevcut yorum tarama testi
        existing = scan_existing_comments(src_pdf)
        assert len(existing) == 1, f"1 mevcut yorum bekleniyordu, bulunan: {len(existing)}"
        assert existing[0].page_number == 1
        assert existing[0].comment_text == "Bu şehir adı kontrol edilecek"
        assert existing[0].author == "Hasan"
        assert existing[0].word_text == "İstanbul", f"Beklenen 'İstanbul', gelen: {existing[0].word_text!r}"
        print("[OK] Mevcut yorum tarama testi gecti.")

        # 2. Onizleme testi (tam kelime: Istanbuldan eslesmemeli!)
        total, per_page = preview_matches(src_pdf, "istanbul", case_sensitive=False, whole_word=True)
        # Sayfa 1: 2 (Istanbul, istanbul), Sayfa 2: 1 (istanbul), Sayfa 4: 2 (ISTANBUL, istanbul!)
        assert total == 5, f"Toplam 5 tam kelime eslesmesi bekleniyordu, bulunan: {total}"
        assert per_page == [(1, 2), (2, 1), (4, 2)], f"Sayfa dagilimi hatali: {per_page}"
        print("[OK] Tam kelime onizleme testi gecti.")

        # 3. Toplu vurgulama + kopya atlama testi
        summary = apply_comments_to_pdf(
            input_pdf=src_pdf,
            output_pdf=out_pdf,
            search_term="istanbul",
            comment_text="Bu şehir adı kontrol edilecek",
            annot_style=ANNOT_TYPE_HIGHLIGHT,
            color_rgb=COMMENT_COLORS["Sarı"],
            author="Hasan",
            case_sensitive=False,
            whole_word=True,
            skip_duplicates=True,
        )
        assert summary.total_matches == 5
        assert summary.skipped_duplicates == 1, f"1 kopya atlanmaliydi, atlanan: {summary.skipped_duplicates}"
        assert summary.added_count == 4, f"4 yeni yorum eklenmeliydi, eklenen: {summary.added_count}"
        assert summary.pages_affected == [1, 2, 4]

        # Kaydedilen PDF'te gercekten 5 yorum (1 eski + 4 yeni) oldugunu dogrula
        final_comments = scan_existing_comments(out_pdf)
        assert len(final_comments) == 5, f"Kaydedilen PDF'te 5 yorum olmali, bulunan: {len(final_comments)}"
        print("[OK] Toplu Highlight + kopya atlama testi gecti.")

        # 4. Cok kelimeli ifade + Alti Cizili testi
        summary_phrase = apply_comments_to_pdf(
            input_pdf=src_pdf,
            output_pdf=out_underline,
            search_term="yapay zeka",
            comment_text="Teknik terim aciklamasi",
            annot_style=ANNOT_TYPE_UNDERLINE,
            color_rgb=COMMENT_COLORS["Mavi"],
            author="Test",
            case_sensitive=False,
            whole_word=True,
        )
        assert summary_phrase.added_count == 2
        assert summary_phrase.pages_affected == [2, 4]
        print("[OK] Cok kelimeli ifade + Underline testi gecti.")

        # 5. Yapiskan not (Sticky Note) testi
        summary_sticky = apply_comments_to_pdf(
            input_pdf=src_pdf,
            output_pdf=out_sticky,
            search_term="yapay zeka",
            comment_text="Not icerigi",
            annot_style=ANNOT_TYPE_STICKY_NOTE,
            color_rgb=COMMENT_COLORS["Yeşil"],
            author="Test",
        )
        assert summary_sticky.added_count == 2
        print("[OK] Yapiskan Not (Sticky Note) testi gecti.")

        # 6. Ayni dosya uzerine dogrudan kaydetme (in-place) testi
        summary_inplace = apply_comments_to_pdf(
            input_pdf=src_pdf,
            output_pdf=src_pdf,
            search_term="istanbul",
            comment_text="Bu şehir adı kontrol edilecek",
            annot_style=ANNOT_TYPE_HIGHLIGHT,
            color_rgb=COMMENT_COLORS["Sarı"],
            author="Hasan",
            case_sensitive=False,
            whole_word=True,
            skip_duplicates=True,
        )
        assert summary_inplace.added_count == 4
        assert summary_inplace.skipped_duplicates == 1
        assert len(scan_existing_comments(src_pdf)) == 5
        print("[OK] Ayni dosya uzerine kaydetme (in-place) testi gecti.")

        # 7. Satir sonu tire ile bolunmus kelimeler (al-\ni ve intro-\nduction) testi
        total_ali, pages_ali = preview_matches(src_pdf, "ali", case_sensitive=False, whole_word=True)
        assert total_ali == 1 and pages_ali == [(5, 1)], f"al-\\ni eslesmedi: {total_ali}, {pages_ali}"
        total_intro, pages_intro = preview_matches(src_pdf, "introduction", case_sensitive=False, whole_word=True)
        assert total_intro == 1 and pages_intro == [(5, 1)], f"intro-\\nduction eslesmedi: {total_intro}, {pages_intro}"
        summary_hyph = apply_comments_to_pdf(
            input_pdf=src_pdf,
            output_pdf=out_pdf,
            search_term="ali",
            comment_text="Bolunmus kelime yorumu",
        )
        assert summary_hyph.added_count == 1
        print("[OK] Satir sonu tireli kelime (al-\\ni, intro-\\nduction) testi gecti.")

        # 8. Kesme isareti (Ali'nin, Ali's) + Unicode NFC testi
        apos_pdf = os.path.join(tmpdir, "kesme.pdf")
        d = pymupdf.open()
        p = d.new_page()
        p.insert_font(fontname="trfont", fontfile=r"C:\Windows\Fonts\arial.ttf")
        p.insert_text((72, 72), "Ali'nin kitabı ve Ali’s book. Alinin ve Alice yok sayılır.", fontname="trfont", fontsize=12)
        d.save(apos_pdf)
        d.close()
        t_apos, _ = preview_matches(apos_pdf, "ali", whole_word=True)
        assert t_apos == 2, f"Ali'nin ve Ali's 2 eslesme vermeli (Alinin/Alice haric), bulunan: {t_apos}"
        print("[OK] Kesme isareti (Ali'nin / Ali's) testi gecti.")

        # 9. Hic yeni yorum yoksa dosyaya dokunmama + kilitli dosyada bekletme + sonradan yazma
        lock_pdf = os.path.join(tmpdir, "kilit.pdf")
        shutil.copyfile(src_pdf, lock_pdf)
        mtime_before = os.path.getmtime(lock_pdf)
        s0 = apply_comments_to_pdf(lock_pdf, lock_pdf, "zzzyok", "x")
        assert s0.added_count == 0 and s0.pending_tmp_path is None
        assert os.path.getmtime(lock_pdf) == mtime_before, "Eslesme yokken dosya degismemeliydi"

        base_count = len(scan_existing_comments(lock_pdf))
        locker = open(lock_pdf, "rb")  # Windows'ta uzerine yazmayi (replace) engeller
        try:
            s1 = apply_comments_to_pdf(lock_pdf, lock_pdf, "yapay zeka", "Birinci")
            assert s1.added_count == 2 and s1.pending_tmp_path, "Kilitli dosyada bekletme bekleniyordu"
            s2 = apply_comments_to_pdf(s1.pending_tmp_path, lock_pdf, "istanbul", "Ikinci")
            assert s2.pending_tmp_path, "Ikinci islem de beklemeye alinmaliydi"
            assert len(scan_existing_comments(lock_pdf)) == base_count, "Kilitliyken orijinal dosya degismemeli"
        finally:
            locker.close()
        os.replace(s2.pending_tmp_path, lock_pdf)  # PDF kapatilinca uygulamanin yaptigi islem
        all_c = scan_existing_comments(lock_pdf)
        texts = sorted(c.comment_text for c in all_c)
        assert texts.count("Birinci") == 2 and texts.count("Ikinci") >= 1, f"Birikmis yorumlar eksik: {texts}"
        assert len(all_c) > base_count + 2
        print("[OK] Kilitli dosyada bekletme ve birikmis yorumlari sonradan yazma testi gecti.")

        # 10. Parola korumali PDF
        enc_pdf = os.path.join(tmpdir, "sifreli.pdf")
        d = pymupdf.open()
        d.new_page().insert_text((72, 72), "gizli metin")
        d.save(enc_pdf, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
        d.close()
        try:
            apply_comments_to_pdf(enc_pdf, enc_pdf, "gizli", "x")
            raise AssertionError("Sifreli PDF hata vermeliydi")
        except PdfEncryptedError:
            pass
        print("[OK] Parola korumali PDF anlasilir hata testi gecti.")

        # 11. Salt okunur dosya
        ro_pdf = os.path.join(tmpdir, "salt_okunur.pdf")
        shutil.copyfile(src_pdf, ro_pdf)
        os.chmod(ro_pdf, stat.S_IREAD)
        try:
            apply_comments_to_pdf(ro_pdf, ro_pdf, "istanbul", "x")
            raise AssertionError("Salt okunur dosya hata vermeliydi")
        except PdfReadOnlyError:
            pass
        finally:
            os.chmod(ro_pdf, stat.S_IWRITE | stat.S_IREAD)
        print("[OK] Salt okunur dosya anlasilir hata testi gecti.")

        # 12. Kalıcı bekleme: uygulama kapanıp açılsa bile işlemler hatırlanır
        import pending_store

        os.environ["PDF_TOPLU_YORUM_STORE"] = os.path.join(tmpdir, "store", "pending.json")
        base_pdf = os.path.join(tmpdir, "kalici.pdf")
        shutil.copyfile(src_pdf, base_pdf)
        base0 = len(scan_existing_comments(base_pdf))
        op1 = {"word": "yapay zeka", "comment": "Kalici-1", "style": ANNOT_TYPE_HIGHLIGHT,
               "color": list(COMMENT_COLORS["Mavi"]), "author": "T", "case_sensitive": False, "whole_word": True}
        locker = open(base_pdf, "rb")
        try:
            sig0 = pending_store.file_signature(base_pdf)
            s = apply_comments_to_pdf(base_pdf, base_pdf, op1["word"], op1["comment"], color_rgb=COMMENT_COLORS["Mavi"], author="T")
            assert s.pending_tmp_path
            registry = {os.path.abspath(base_pdf): {"tmp": s.pending_tmp_path, "sig": sig0, "ops": [op1]}}
            pending_store.save_pending(registry)
            # Uygulama kapanıyor -> yeniden açılıyor (diskten yükle)
            reloaded = pending_store.load_pending()
            assert list(reloaded) == list(registry) and reloaded[os.path.abspath(base_pdf)]["ops"][0]["comment"] == "Kalici-1"
            # PDF hâlâ açık (kilitli) -> beklemeye devam
            assert pending_store.finalize_entry(os.path.abspath(base_pdf), reloaded[os.path.abspath(base_pdf)]) == pending_store.RESULT_LOCKED
        finally:
            locker.close()
        # PDF kapandı -> uygulama açılınca (ya da bekleme döngüsünde) uygulanır
        assert pending_store.finalize_entry(os.path.abspath(base_pdf), reloaded[os.path.abspath(base_pdf)]) == pending_store.RESULT_APPLIED
        assert len([c for c in scan_existing_comments(base_pdf) if c.comment_text == "Kalici-1"]) == 2
        pending_store.save_pending({})
        assert pending_store.load_pending() == {}
        print("[OK] Kalıcı bekleme (uygulama kapanıp açılsa da) testi gecti.")

        # 13. PDF bekleme süresince başka biri tarafından değiştirildiyse işlemler yeniden uygulanır
        chg_pdf = os.path.join(tmpdir, "degisen.pdf")
        shutil.copyfile(src_pdf, chg_pdf)
        sig_old = pending_store.file_signature(chg_pdf)
        s = apply_comments_to_pdf(chg_pdf, chg_pdf, op1["word"], op1["comment"], color_rgb=COMMENT_COLORS["Mavi"], author="T")
        # Kilitsiz olduğu için doğrudan yazıldı; sahte bekleyen kayıt oluştur
        assert s.pending_tmp_path is None
        shutil.copyfile(src_pdf, chg_pdf)  # dosya geri alındı (kullanıcı Acrobat'ta başka değişiklik yaptı gibi)
        d = pymupdf.open(chg_pdf)
        a = d[0].add_text_annot((300, 300), "Kullanicinin kendi notu")
        a.set_info(content="Kullanicinin kendi notu")
        a.update()
        d.saveIncr()
        d.close()
        entry = {"tmp": os.path.join(tmpdir, "yok.pdf"), "sig": sig_old, "ops": [op1]}
        assert pending_store.finalize_entry(os.path.abspath(chg_pdf), entry) == pending_store.RESULT_APPLIED
        cs = [c.comment_text for c in scan_existing_comments(chg_pdf)]
        assert "Kullanicinin kendi notu" in cs and cs.count("Kalici-1") >= 2, f"Kullanici notu korunmalı ve yorumlar eklenmeli: {cs}"
        print("[OK] Bekleme süresince değişen PDF'te işlemleri yeniden uygulama testi gecti.")
        del os.environ["PDF_TOPLU_YORUM_STORE"]

        # 14. Ekli/cogul halleri dahil et (introduction -> introductions)
        suf_pdf = os.path.join(tmpdir, "ekli.pdf")
        d = pymupdf.open()
        p = d.new_page()
        p.insert_text((72, 72), "Introduction, introductions, INTRODUCTIONS. Reintroduction ve introductionxxxxxxx yok.", fontsize=11)
        d.save(suf_pdf)
        d.close()
        t_exact, _ = preview_matches(suf_pdf, "introduction", whole_word=True, prefix_match=False)
        t_pref, _ = preview_matches(suf_pdf, "introduction", whole_word=True, prefix_match=True)
        assert t_exact == 1, f"Sadece tam kelime: 1 bekleniyordu, bulunan {t_exact}"
        assert t_pref == 3, f"Ekli halleriyle 3 bekleniyordu (Introduction, introductions, INTRODUCTIONS), bulunan {t_pref}"
        print("[OK] introduction / introductions (ekli-cogul hali) testi gecti.")

        # 15. Toplu yorum degistirme (crude -> ham) + kismi degistirme + kilitli/kalici akis
        rep_pdf = os.path.join(tmpdir, "degistir.pdf")
        d = pymupdf.open()
        p = d.new_page()
        p.insert_text((72, 72), "kelime bir kelime iki kelime uc", fontsize=11)
        pg2 = d.new_page()
        pg2.insert_text((72, 72), "baska sayfa", fontsize=11)
        d.save(rep_pdf)
        d.close()
        apply_comments_to_pdf(rep_pdf, rep_pdf, "kelime", "crude")
        apply_comments_to_pdf(rep_pdf, rep_pdf, "sayfa", "Crude oil kaba")
        assert sum(c.comment_text == "crude" for c in scan_existing_comments(rep_pdf)) == 3
        r = replace_comments_in_pdf(rep_pdf, rep_pdf, "CRUDE", "ham")  # buyuk/kucuk harf duyarsiz, tam eslesme
        assert r.added_count == 3 and r.pages_affected == [1], f"{r}"
        cs = [c.comment_text for c in scan_existing_comments(rep_pdf)]
        assert cs.count("ham") == 3 and "Crude oil kaba" in cs, cs  # kismi yorum dokunulmadi
        r2 = replace_comments_in_pdf(rep_pdf, rep_pdf, "crude", "ham", partial=True)
        cs2 = [c.comment_text for c in scan_existing_comments(rep_pdf)]
        assert "ham oil kaba" in cs2 and r2.added_count == 1, cs2
        r3 = replace_comments_in_pdf(rep_pdf, rep_pdf, "yokboylemetin", "x")
        assert r3.total_matches == 0 and r3.added_count == 0
        # Kilitliyken degistirme beklemeye alinir, sonra uygulanir
        locker = open(rep_pdf, "rb")
        try:
            r4 = replace_comments_in_pdf(rep_pdf, rep_pdf, "ham", "HAM2")
            assert r4.added_count == 3 and r4.pending_tmp_path
        finally:
            locker.close()
        os.replace(r4.pending_tmp_path, rep_pdf)
        assert [c.comment_text for c in scan_existing_comments(rep_pdf)].count("HAM2") == 3
        # Kalici kayit uzerinden yeniden uygulama (kind=replace)
        os.environ["PDF_TOPLU_YORUM_STORE"] = os.path.join(tmpdir, "store2", "pending.json")
        entry = {"tmp": os.path.join(tmpdir, "yok2.pdf"), "sig": [0, 0],
                 "ops": [{"kind": "replace", "old": "HAM2", "new": "son", "partial": False, "case_sensitive": False}]}
        assert pending_store.finalize_entry(os.path.abspath(rep_pdf), entry) == pending_store.RESULT_APPLIED
        assert [c.comment_text for c in scan_existing_comments(rep_pdf)].count("son") == 3
        del os.environ["PDF_TOPLU_YORUM_STORE"]
        print("[OK] Yorumlari toplu degistirme (crude -> ham) testi gecti.")

        # 16. Ayarlarin (renk vb.) kalici hatirlanmasi
        import settings_store

        os.environ["PDF_TOPLU_YORUM_SETTINGS"] = os.path.join(tmpdir, "ayar", "settings.json")
        settings_store.save_settings({"color": "Turuncu", "author": "Hasan"})
        assert settings_store.load_settings() == {"color": "Turuncu", "author": "Hasan"}
        del os.environ["PDF_TOPLU_YORUM_SETTINGS"]
        print("[OK] Ayar kaydetme/yukleme testi gecti.")

        # 17. Kelime bazli toplu yorum degistirme (sadece secili kelimenin yorumu degissin)
        wrep_pdf = os.path.join(tmpdir, "kelime_degistir.pdf")
        d = pymupdf.open()
        p = d.new_page()
        p.insert_text((72, 72), "crude oil and rough stone and crude metal", fontsize=11)
        d.save(wrep_pdf)
        d.close()
        apply_comments_to_pdf(wrep_pdf, wrep_pdf, "crude", "kaba")
        apply_comments_to_pdf(wrep_pdf, wrep_pdf, "rough", "kaba")
        assert sum(c.comment_text == "kaba" for c in scan_existing_comments(wrep_pdf)) == 3
        rw = replace_comments_batch(
            wrep_pdf,
            wrep_pdf,
            [{"old": "kaba", "new": "ham", "partial": False, "word": "crude"}],
        )
        assert rw.added_count == 2, f"Sadece 2 crude degismeliydi: {rw}"
        after_w = [(c.word_text.lower(), c.comment_text) for c in scan_existing_comments(wrep_pdf)]
        assert after_w.count(("crude", "ham")) == 2, after_w
        assert after_w.count(("rough", "kaba")) == 1, after_w
        print("[OK] Kelime bazli toplu yorum degistirme (crude -> ham, rough korunur) testi gecti.")

        # 18. Yorum tipini degistirme (Highlight -> Underline -> Sticky Note -> Highlight)
        style_pdf = os.path.join(tmpdir, "tip_degistir.pdf")
        d = pymupdf.open()
        p = d.new_page()
        p.insert_text((72, 72), "crude oil and crude metal", fontsize=11)
        d.save(style_pdf)
        d.close()
        apply_comments_to_pdf(style_pdf, style_pdf, "crude", "ham", annot_style=ANNOT_TYPE_HIGHLIGHT)
        assert [c.annot_type for c in scan_existing_comments(style_pdf)] == ["Highlight", "Highlight"]
        # Sadece tip degistir (metin ayni kalsin): Highlight -> Underline
        rs1 = replace_comments_batch(
            style_pdf,
            style_pdf,
            [{"old": "ham", "new": "ham", "word": "crude", "old_style": "highlight", "new_style": ANNOT_TYPE_UNDERLINE}],
        )
        assert rs1.added_count == 2
        assert [c.annot_type for c in scan_existing_comments(style_pdf)] == ["Underline", "Underline"]
        # Hem metin hem tip degistir: Underline -> Sticky Note (Text)
        rs2 = replace_comments_batch(
            style_pdf,
            style_pdf,
            [{"old": "ham", "new": "islenmemis", "word": "crude", "old_style": "underline", "new_style": ANNOT_TYPE_STICKY_NOTE}],
        )
        assert rs2.added_count == 2
        after_s2 = [(c.annot_type, c.comment_text) for c in scan_existing_comments(style_pdf)]
        assert after_s2 == [("Text", "islenmemis"), ("Text", "islenmemis")], after_s2
        # Sticky Note -> tekrar Highlight
        rs3 = replace_comments_batch(
            style_pdf,
            style_pdf,
            [{"old": "islenmemis", "new": "islenmemis", "old_style": "text", "new_style": ANNOT_TYPE_HIGHLIGHT}],
        )
        assert rs3.added_count == 2
        assert [c.annot_type for c in scan_existing_comments(style_pdf)] == ["Highlight", "Highlight"]
        print("[OK] Yorum tipi degistirme (Highlight <-> Underline <-> Sticky Note) testi gecti.")

        # 19. Kelime ailesi (introduction -> introductory (adj.), introduce (v.)) testi
        fam_pdf = os.path.join(tmpdir, "aile.pdf")
        d = pymupdf.open()
        p = d.new_page()
        p.insert_text((72, 72), "This introduction and introductory chapter introduced the crude and crudely built model.", fontsize=11)
        d.save(fam_pdf)
        d.close()
        # Kapaliyken sadece introduction
        t_off, _ = preview_matches(fam_pdf, "introduction", whole_word=True, include_word_family=False)
        assert t_off == 1, f"Aile kapaliyken 1 bekleniyordu, bulunan: {t_off}"
        # Acikken introduction + introductory (adj.) + introduced (v.)
        s_fam = apply_comments_to_pdf(
            fam_pdf, fam_pdf, "introduction", "giris", include_word_family=True
        )
        assert s_fam.added_count == 3, f"3 eslesme bekleniyordu, eklenen: {s_fam.added_count}"
        fam_comments = sorted((c.word_text.lower(), c.comment_text) for c in scan_existing_comments(fam_pdf))
        assert ("introduction", "giris") in fam_comments, fam_comments
        assert ("introductory", "giris (adj.)") in fam_comments, fam_comments
        assert ("introduced", "giris (v.)") in fam_comments, fam_comments
        # crude -> crudely (adv.)
        s_crude = apply_comments_to_pdf(
            fam_pdf, fam_pdf, "crude", "ham", include_word_family=True
        )
        assert s_crude.added_count == 2
        crude_comments = [(c.word_text.lower(), c.comment_text) for c in scan_existing_comments(fam_pdf)]
        assert ("crude", "ham") in crude_comments and ("crudely", "ham (adv.)") in crude_comments, crude_comments
        print("[OK] Kelime ailesi (adj./v./adv. etiketli) testi gecti.")

        # 20. Yorum rengi degistirme + yorum silme testi
        cd_pdf = os.path.join(tmpdir, "renk_sil.pdf")
        d = pymupdf.open()
        p = d.new_page()
        p.insert_text((72, 72), "crude oil and rough stone and crude metal", fontsize=11)
        d.save(cd_pdf)
        d.close()
        apply_comments_to_pdf(cd_pdf, cd_pdf, "crude", "ham", color_rgb=COMMENT_COLORS["Sarı"])
        apply_comments_to_pdf(cd_pdf, cd_pdf, "rough", "kaba", color_rgb=COMMENT_COLORS["Sarı"])
        # Sadece crude rengini Turuncu yap
        rc = replace_comments_batch(
            cd_pdf,
            cd_pdf,
            [{"old": "ham", "new": "ham", "word": "crude", "new_color": list(COMMENT_COLORS["Turuncu"])}],
        )
        assert rc.added_count == 2
        by_word = [(c.word_text.lower(), color_name_from_rgb(c.color)) for c in scan_existing_comments(cd_pdf)]
        assert by_word.count(("crude", "Turuncu")) == 2 and ("rough", "Sarı") in by_word, by_word
        # Sadece crude yorumlarini sil
        rd = replace_comments_batch(
            cd_pdf,
            cd_pdf,
            [{"old": "ham", "new": "", "word": "crude", "delete": True}],
        )
        assert rd.added_count == 2
        remaining = scan_existing_comments(cd_pdf)
        assert len(remaining) == 1 and remaining[0].word_text.lower() == "rough"
        print("[OK] Yorum rengi degistirme ve toplu yorum silme testi gecti.")

        # 21. Dinamik paralel parca sayisi ve paralel tarama dogrulama testi
        assert choose_worker_count(50) == 1
        assert choose_worker_count(119) == 1
        assert choose_worker_count(150) <= 2
        assert choose_worker_count(300) <= 4
        assert choose_worker_count(600) <= 6
        par_hits = _collect_matches_parallel(
            src_pdf, 5, "istanbul", False, True, False, {}, workers=2
        )
        par_total = sum(len(v) for v in par_hits.values())
        seq_total, _ = preview_matches(src_pdf, "istanbul", case_sensitive=False, whole_word=True)
        assert par_total == seq_total == 5, f"Paralel ({par_total}) != tek islem ({seq_total})"
        print("[OK] Dinamik paralel tarama testi gecti.")

        print("\nTUM TESTLER BASARIYLA GECTI!")


if __name__ == "__main__":
    run_tests()
