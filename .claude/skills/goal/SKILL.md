---
name: goal
description: Kaydedilmiş oturum hedefini oluşturur, sorgular veya kapatır. /goal ya da açık hedef takibi istendiğinde kullan.
---

# Hedef ve Görev Takibi (/goal)

Bu yetenek, yapay zeka ajanlarının oturum boyunca kullanıcının koyduğu hedefi unutmadan odaklanmasını ve iş bitince hedefi resmen tamamlamasını sağlar.

## Kullanım Senaryoları

1. **Aktif Hedefi Görme / Sorgulama:**
   ```bash
   python3 .claude/scripts/goal.py status
   ```

2. **Yeni Hedef Başlatma:**
   ```bash
   python3 .claude/scripts/goal.py set "Hedef açıklaması" --project "Proje Adı"
   ```

3. **Hedefi Başarıyla Tamamlama:**
   ```bash
   python3 .claude/scripts/goal.py complete "Yapılan çalışmaların ve testlerin net özeti"
   ```

4. **Tüm Hedefleri Listeleme:**
   ```bash
   python3 .claude/scripts/goal.py list
   ```

5. **Hedefi İptal Etme / Temizleme:**
   ```bash
   python3 .claude/scripts/goal.py clear
   ```

## Ajan Davranış Kuralı
Kullanıcı bir komutun sonuna veya mesajına `/goal` eklediğinde, o oturumun hedefi bellidir:
- Eğer aktif hedef yoksa, kullanıcının talebini hedef olarak `python3 .claude/scripts/goal.py set "..."` ile kaydet.
- Tüm adımları otonom yerine getir, test et ve doğrula.
- Tüm adımlar başarıyla bittiğinde `python3 .claude/scripts/goal.py complete "..."` çalıştırarak hedefi kapat. Kullanıcıya asla "neden hala aktif goal var" dedirtme.
