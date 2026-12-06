<p align="center">
  <img src="app_icon.png" width="96" alt="icon">
</p>

<h1 align="center">PDF Toplu Yorum</h1>

<p align="center">
  Bir PDF dosyasındaki bir kelime veya ifadenin geçtiği tüm sayfalara tek seferde yorum ekleyin ve mevcut yorumları kolayca toplu düzenleyin.
</p>

<p align="center">
  <a href="README.md">English</a> | <strong>Türkçe</strong>
</p>

---

## Ne İşe Yarar?

**PDF Toplu Yorum** (`PDF Batch Commenter`), Python, Tkinter ve PyMuPDF ile geliştirilmiş hızlı ve hafif bir Windows masaüstü uygulamasıdır. Uzun ders kitaplarında aynı kelimeyi onlarca veya yüzlerce kez tek tek seçip yorum eklemek yerine, kelimeyi ve yorumunu bir kez girersiniz; uygulama belgedeki tüm eşleşmeleri bularak standart ISO PDF anotasyonlarını (`Vurgulu Yorum`, `Altı Çizili Yorum` veya `Yapışkan Not`) doğrudan PDF dosyasına işler. Ücretli bir PDF düzenleyici gerektirmez.

Özellikle İngilizce ders kitapları, akademik makaleler veya yabancı dildeki kitaplar okunurken kişisel sözlük oluşturmak için pratik bir çözüm sunar.

---

## Ekran Görüntüleri

### Yorum Ekle (Arama Kapsamı ve Canlı Belge Özeti)
![Yorum Ekle Sekmesi](docs/tr-yorum-ekle.png)

### Yorumları Toplu Düzenle (3 Seviyeli Tablo, Filtreler ve Cümle Bağlamı)
![Yorumları Toplu Düzenle Sekmesi](docs/tr-toplu-duzenle.png)

<details>
<summary><strong>Genişletilmiş 3 seviyeli ağaç ve canlı cümle bağlamı önizlemesini gör</strong></summary>

![Genişletilmiş 3 Seviyeli Ağaç ve Cümle Bağlamı](docs/tr-toplu-duzenle-detay.png)

</details>

---

## Özellikler

### Yorum Ekle Sekmesi
- **Sade Giriş ve Görünüm Ayarları:** Yer tutucu ipuçlarıyla desteklenen kelime/ifade ve yorum alanları; yorum tipi (**Vurgulu Yorum**, **Altı Çizili Yorum**, **Yapışkan Not**), 5 renk (**Sarı**, **Yeşil**, **Mavi**, **Pembe**, **Turuncu**) ve yazar adı seçimi.
- **Arama Kapsamı (Canlı Açıklamalı):** Üç moddan birini seçin:
  - **Tam ve ekli biçimler** — çoğul ve ek almış biçimleri de dahil eder (ör. `kitap → kitaplar`).
  - **Yalnızca tam kelime** — yalnızca yazılan kelimeyi birebir bulur; ek almış biçimleri dahil etmez.
  - **Kısmi eşleşme (her yerde)** — başka kelimelerin içinde geçen bölümleri de bulur (ör. `kan → bakan`).
- **Kelime Ailesi ve Yoruma Tür Etiketi Ekle (İsteğe Bağlı):** Türev biçimleri de yakalar (ör. `approximate → approximately (zarf)`), PDF yorumunun sonuna kelime türünü ekler (`(sıfat)`, `(fiil)`, `(isim)`, `(zarf)`, `(edat)`, `(bağlaç)`, `(zamir)`; bilinmeyenler için `(?)`) ve kelime kutusunun yanında canlı tür rozetini gösterir. İngilizce ve Türkçe çevrimdışı olarak yerleşiktir; 12 ek dil (Fransızca, Japonca, İspanyolca, İtalyanca, Portekizce, Arapça, Çince, Felemenkçe, Lehçe, İsveççe, Fince, Yunanca) Open Multilingual Wordnet (OMW 1.4) üzerinden tek tıkla indirilebilir.
- **Büyük/Küçük Harf Duyarlılığı ve Sayfa Aralığı:** İsteğe bağlı büyük/küçük harf duyarlılığı ve sayfa aralığı filtresi (ör. `1-50` veya `1-5, 10`; boş bırakılırsa tüm sayfalar).
- **Canlı Uyarı ve Kelime Türü Rozeti:** Girilen kelimenin sözlük türünü anlık gösterir ve belgede o kelimede zaten yorum varsa uyarı verir (`⚠ Bu kelimede zaten N yorum var`).
- **Canlı Belge Özeti Kartı:** Yüklenen PDF için toplam sayfa sayısını, mevcut yorum adedini, farklı kelime grubu sayısını ve bekleyen işlem durumunu anlık gösterir.
- **Toplu İçe Aktar:** Dışa aktarılmış Excel/CSV dosyalarından veya `kelime = yorum` biçimindeki satırlardan tek seferde toplu yorum ekleyin (isteğe bağlı olarak satır bazlı renk ve tip bilgisini koruyarak).

### Yorumları Toplu Düzenle Sekmesi
- **3 Seviyeli Gruplu Tablo (Satır Açıldığında Yüklenir):** Yorumları **aranan kelime → bulunan yazılışlar → tekil sayfalar** düzeninde gruplar; tekil sayfalar yalnızca satır açıldığında yüklenir, böylece binlerce yorumda bile akıcı çalışır.
- **İsteğe Bağlı Tür Sütunu (`Kelime türlerini göster`), Arama ve Filtreler:** **Kelime türlerini göster** kutucuğuyla tablodaki **Tür** sütununu (isim/sıfat/fiil/zarf) istediğiniz zaman açıp kapatın; anahtar kelime, yorum tipi veya renge göre anlık filtreleme ve tüm sütun başlıklarına göre sıralama yapın.
- **Cümle Bağlamı Önizleme (`◀` / `▶`):** Seçilen grup veya tekil geçiş için o sayfadaki cümle bağlamını gösterir ve geçişler arasında gezinmenizi sağlar.
- **Toplu Güncelleme ve Silme:** Seçili yorumların metnini, tipini (`Vurgulu ↔ Altı Çizili ↔ Yapışkan Not`) ve rengini toplu değiştirin (açılır listelerde aktif değer `(Mevcut)` etiketiyle gösterilir) veya kalıcı olarak silin.
- **Dışa Aktar:** Listeyi **Excel / CSV** (`;` ayraçlı, UTF-8 BOM) veya **Anki / Flashcard** (`.txt`) biçiminde dışa aktarın.

### Genel
- **5 Adımlı Son İşlemi Geri Al:** PDF başına son ekleme, düzenleme veya silme işlemlerini `↩ Son İşlemi Geri Al` ile geri döndürün.
- **PDF Açıkken Güvenli Kayıt:** Hedef PDF başka bir görüntüleyicide açıkken yapılan işlemler kuyrukta saklanır ve PDF kapatıldığı anda dosyaya otomatik yazılır (uygulama kapatılıp açılsa da korunur; *"Bu uyarıyı bir daha gösterme"* seçeneğiyle).
- **Büyük PDF'lerde Yüksek Hız:** 1.000+ sayfalık belgeler ve binlerce yorum için RAM önbelleği, sayfa başına tek geçişte metin çıkarma, dinamik paralel tarama ve düzenleme sonrası yalnızca değişen sayfaları tarayan kısmi yenileme.
- **Akıllı Metin Eşleştirme:** Türkçe `İ/i` ve `I/ı` dönüşümleri, satır sonu tire bölünmeleri (`intro-` + `duction`) ve kesme işaretli ekler (`Ali'nin`, `Ali's`).
- **Anlık Çift Dilli Arayüz (`EN | TR`):** Sağ üst köşeden tek tıkla İngilizce ve Türkçe arasında geçiş.

---

## Başlangıç

### Seçenek 1: Tek Dosya `.exe` (Önerilen)
1. [Releases](https://github.com/rambosman07/PDF-Batch-Commenter/releases) sayfasından `PDF-Batch-Commenter.exe` dosyasını indirin.
2. Windows 10/11'de çift tıklayarak doğrudan çalıştırın — Python kurulumu gerekmez.

> [!NOTE]
> Bu açık kaynak sürüm şimdilik ticari kod imzalama sertifikasıyla imzalanmadığı için ilk açılışta Windows SmartScreen *"Bilinmeyen yayımcı"* uyarısı gösterebilir. **Ek bilgi → Yine de çalıştır** diyebilir, Releases sayfasındaki SHA-256 özetini doğrulayabilir veya aşağıdan kaynak koddan kendiniz derleyebilirsiniz.

### Seçenek 2: Kaynak Koddan Çalıştırma
Windows 10/11 ve **Python 3.10+** gerektirir.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

### `.exe` Dosyası Derleme
```powershell
pip install -r requirements-dev.txt
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

### Testleri Çalıştırma
```powershell
python test_engine.py
python test_gui_settings.py
```

---

## Proje Yapısı

| Dosya | Açıklama |
| :--- | :--- |
| `app.py` | Tkinter masaüstü arayüzü, sekmeler, Belge Özeti kartı, Geri Al yığını ve arka plan iş parçacıkları |
| `pdf_engine.py` | PyMuPDF tabanlı arama, yorum ekleme/düzenleme/silme, paralel tarama ve cümle bağlamı motoru |
| `i18n.py` | Türkçe (`tr`) ve İngilizce (`en`) arayüz metinleri ve yerelleştirilmiş kelime türü etiketleri |
| `word_families.py` | Çevrimdışı kelime ailesi / tür sorgulama ve OMW 1.4 dil paketi indirici |
| `word_families.json.gz` | Yerleşik çevrimdışı İngilizce WordNet kelime ailesi veri seti |
| `synset_links.json.gz` | İndirilen OMW sözlüklerini oluşturmak için kullanılan eş anlam kümesi (synset) bağlantıları |
| `vocab_io.py` | Excel/CSV ve Anki dışa aktarma ile toplu liste ayrıştırıcı |
| `pending_store.py` | Hedef PDF açıkken yapılan değişiklikler için kalıcı bekleme kuyruğu |
| `settings_store.py` | `%APPDATA%` içinde saklanan kalıcı kullanıcı ayarları |
| `build_exe.ps1` | Tek dosya `.exe` paketlemesi için PowerShell derleme betiği |
| `PDF-Batch-Commenter.spec` | Sözlük verilerini, sürüm bilgisini ve uygulama ikonlarını paketleyen PyInstaller yapılandırması |
| `version_info.txt` | Windows ürün ve sürüm üst verileri (`PDF Batch Commenter`) |
| `.github/workflows/build.yml` | Testleri çalıştırıp Windows `.exe` ve SHA-256 özeti üreten GitHub Actions iş akışı |
| `docs/` | README dosyalarında kullanılan İngilizce ve Türkçe ekran görüntüleri |
| `test_engine.py` | PDF motoru, eşleştirme kuralları, kelime ailesi ve bekleyen kuyruk birim testleri |
| `test_gui_settings.py` | Arayüz durumu, ağaç gruplama, bağlam gezinme, Geri Al ve yerelleştirme testleri |
| `app_icon.ico` / `app_icon.png` | Windows kısayolları ve pencere başlıkları için çok boyutlu uygulama ikonları |

---

## Yapay Zekâ Desteği

Bu proje **Hasan Osman** tarafından tasarlanmış, yönlendirilmiş ve gözden geçirilmiş; kod yazımı, hata ayıklama, otomatik testler ve arayüz metinlerinin iyileştirilmesi süreçlerinde yapay zekâ kodlama asistanından (**Google Antigravity**) yararlanılmıştır. Tüm özellikler ve derlemeler geliştirici tarafından test edilip doğrulanmıştır.

---

## Teşekkür ve Lisans

- [PyMuPDF](https://github.com/pymupdf/PyMuPDF) (AGPL-3.0) ile geliştirilmiştir.
- İngilizce kelime aileleri Princeton [WordNet](https://wordnet.princeton.edu/) kaynağından türetilmiştir; indirilebilir dil paketleri [Open Multilingual Wordnet (OMW 1.4)](https://omwn.org/) verilerini kullanır.
- PyMuPDF'in AGPL-3.0 lisansı gereği **GNU AGPL-3.0** ile lisanslanmıştır — ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
- Geliştirici: **Hasan Osman** ([@rambosman07](https://github.com/rambosman07)).
