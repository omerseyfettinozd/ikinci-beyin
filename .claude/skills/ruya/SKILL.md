---
name: ruya
description: Kuyruk (Action-Queue, Open-Loops) gürültüsünü ayıklar; ajan iç adımlarını, bağlamsız soruları ve tekrarları geri alınabilir şekilde emekliye ayırır, gerçek işleri bırakır. "rüya", "kuyruğu temizle", "açık işleri ayıkla" denince ya da kuyruk yeniden şiştiğinde kullan.
---

# Rüya: kuyruk ayıklama

Kuyruk maddeleri oturum özetlerinden makineyle çıkarılır; ajan oturumlarının iç adımları ve aynı işin kopyaları birikir. İlk büyük temizlik 2026-12-02'de yapıldı (2865 maddeden 2302'si emekli).

## Akış

1. Dışa aktar (daha önce incelenenler atlanır; tüm açık kayıtları yeniden taramak için `--yeniden` ekle):
   ```bash
   python3 .claude/scripts/ruya.py disa-aktar <scratchpad>/ruya
   python3 .claude/scripts/ruya.py disa-aktar --yeniden <scratchpad>/ruya
   ```
2. Her `parcaN.jsonl` için bir ajan (Gemini 4 Hydrogen; kota yoksa Claude Haiku alt ajanı) `siniflandirma.md` talimatıyla `sonucN.json` yazar. Parçalar bağımsızdır, paralel çalıştır.
3. Kontrol et: her sonuçtan kategori başına birkaç örneği metniyle aç; tüm id'lerin girdide olduğunu doğrula. Tutarsızsa o parçayı yeniden yaptır.
4. Uygula: önce dry-run, sonra `--evet`:
   ```bash
   python3 .claude/scripts/ruya.py uygula <scratchpad>/ruya/sonuc*.json
   python3 .claude/scripts/ruya.py uygula <scratchpad>/ruya/sonuc*.json --evet
   python3 .claude/scripts/memory_maintain.py --quiet   # kuyruk dosyalarını yeniden üret
   ```
5. Kullanıcıya kısa rapor: kaç madde emekli, kaç gerçek kaldı, GERCEK'ten en anlamlı birkaç örnek.

## Kurallar

- Yalnız IC / BAGLAMSIZ / TEKRAR emekli olur; GERCEK'e dokunma. Emin değilsen GERCEK.
- Emekli kayıt silinmez; geri almak: `python3 echo.py queue unretire "<metin parçası>"`.
- Uygulamadan önce Memory-Records.json commitli olsun (git de bir yedek).
