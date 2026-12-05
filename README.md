# PDF Toplu Yorum Ekleme (Adobe Acrobat Uyumlu)

Bir PDF dosyasında belirli bir kelimeye (veya ifadeye) eklediğiniz yorumu, belgedeki **diğer tüm sayfalardaki aynı kelimeye** otomatik olarak ekleyen Windows masaüstü uygulaması.

Oluşturulan yorumlar **gerçek PDF anotasyonları** (`Highlight`, `Underline` veya `Sticky Note`) olduğu için **Adobe Acrobat Reader** ve **Adobe Acrobat Pro**'da tam uyumlu şekilde açılır, düzenlenir ve silinebilir.

## Nasıl Çalıştırılır?

Klasör içindeki **`PDF_Toplu_Yorum_Baslat.vbs`** (veya `PDF_Toplu_Yorum_Baslat.bat`) dosyasına çift tıklamanız yeterlidir.

## Nasıl Kullanılır?

1. **PDF Seç...** butonuna tıklayıp PDF dosyanızı seçin.
2. Eğer PDF içinde Adobe Acrobat ile daha önce eklediğiniz bir yorum varsa, **2. bölümde** otomatik olarak listelenir. Seçtiğinizde ilgili kelime ve yorum metni alt alanlara kendiliğinden dolar.
3. İsterseniz kelimeyi ve yorum metnini manuel olarak da yazabilirsiniz.
4. Yorum tipini (*Vurgulu Yorum*, *Altı Çizili Yorum* veya *Yapışkan Not*) ve rengini seçin.
5. **Eşleşmeleri Önizle** ile hangi sayfalarda kaç kez geçtiğini görebilirsiniz.
6. **Yorumları Ekle ve Kaydet** butonuna tıklayıp yeni PDF'i kaydedin.
7. İşlem bitince **Kaydedilen PDF'i Aç** butonuna tıklayarak doğrudan Adobe Acrobat'ta kontrol edebilirsiniz.

## Özellikler

- Adobe Acrobat'ta daha önce eklenmiş yorumları otomatik tanıma ve diğer sayfalara çoğaltma
- Türkçe karakterlere (`İ/i`, `I/ı`, `ş`, `ğ`, `ü`, `ö`, `ç`) tam uyumlu arama
- Sadece tam kelime eşleşmesi (ör. `"İstanbul"` ararken `"İstanbuldan"` kelimesini atlar)
- Aynı yerde aynı yorum zaten varsa tekrar eklememe (çift yorum oluşumunu engeller)
- Orijinal PDF'i bozmadan yeni dosya (`_yorumlu.pdf`) olarak kaydetme
