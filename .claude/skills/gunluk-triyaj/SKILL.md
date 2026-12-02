---
name: gunluk-triyaj
description: Kullanıcı "bugün ne yapmalıyım", "bugün ne yapalım", "ne yapsam", "ne yapalım", "sırada ne var", "nereden devam edeyim" diye sorduğunda projelerine, yarım işlerine ve bekleyen kararlarına bakıp kısa, kişiye özel bir öncelik sırası çıkarır.
---

# Bugün ne yapmalıyım?

Genel tavsiye verme; kullanıcının gerçek durumuna dayan.

## 1. Durumu topla

```bash
python3 .claude/scripts/triyaj.py
```

Çıktı (model yok, ~0,1 sn): yarım/push edilmemiş depolar, son hareketli depolar, Last-Session'daki son girişler ve "Sırada / bekliyor / denenmedi" cümleleri, son değişen proje notları, son 14 günün kuyruk maddeleri, bekleyen Yakala kartları.

Kaynak güveni: git durumu kesin; Last-Session yol gösterir ama bayat olabilir (gerekirse ilgili `300-Projects/<proje>.md` notunun son bölümünü aç); kuyruk maddeleri otomatik çıkarım; başsız ajan oturumları ve onay soruları artık girmiyor, eski maddeler 14/30 günde kendiliğinden emekli olur. Yine de destek olarak kullan. Makine üretimi dosyalar (Memory-*, kuyruklar, Auto-Status) "commitlenmemiş" sayısına girmez.

## 2. Önceliklendir

Sıralama ölçütleri:
1. **Kayıp riski:** commitlenmemiş ya da push edilmemiş iş (özellikle günlerdir duruyorsa).
2. **Kullanıcıyı bekleyen:** "kullanıcıya göstermek", "onay", "karar", "gerçek cihazda denemek" gibi yalnız kullanıcının yapabileceği adımlar; kısa sürenler öne.
3. **Yarım kalan ve sırası belli olan:** "Sırada:" ile biten son oturumlar.
4. **Momentum:** son günlerde üzerinde çalışılan proje.

Kurallar: tarihleri triyaj çıktısındaki zamana göre söyle (Last-Session'da bugünün tarihi varsa "bugün" de, "dün" deme). Profil belirsizliği (ör. bir projenin hangi kütüphaneyi kullandığı) iş değildir; öneri yapma. 6 haftadır dokunulmamış projeyi "ana proje" diye öne alma; momentum son commit tarihine göre.

Kullanıcının o anki isteği (ör. "kafam yorgun, kolay bir şey") sıralamayı değiştirir.

## 3. Yanıt biçimi (kısa, Türkçe)

- **Bugün için 3 öneri:** her biri bir satır: ne, neden (kanıt: depo/not/tarih), ilk adım. Ajanın yapabileceklerini "ben yaparım" diye belirt.
- **Senin elini bekleyenler:** yalnız kullanıcının yapabileceği işler (en çok 3).
- **Dikkat:** varsa kayıp riski olan depo(lar), tek satır.

Sonunda "Hangisiyle başlayalım?" diye sor. Kuyruğu bütünüyle listeleme; yalnız öneriye kanıt olan maddeyi an.
