---
name: learn
description: Kullanıcının kalıcı olarak kaydetmek istediği ajan kuralını yönetir. /learn, /kural veya açık kalıcı kural kaydı istendiğinde kullan.
---

# Kural ve Refleks Öğrenme (/learn)

Bu yetenek kalıcı olarak kaydedilmesi istenen kuralları kapsamına göre işler. Açık `learn` ortak kural kaydeder; `scan` yalnız inceleme adayı üretir. Proje kuralını ilgili `Scoped-Rules.md` bölümünde mevcut ifadeyle birleştir.

## Kullanım

1. **Açık Kural Öğrenme:**
   ```bash
   python3 .claude/scripts/rule_learner.py learn --text "Kural metni" --reason "Gerekçe"
   ```

2. **Mevcut Kuralları Listeleme:**
   ```bash
   python3 .claude/scripts/rule_learner.py list
   ```

3. **Oturum Günlüğünden / Transkriptten Otomatik Kural Tarama:**
   ```bash
   python3 .claude/scripts/rule_learner.py scan --transcript <yol>
   ```

## Kapsam

Kalıcı ortak tercih `Kurallar.md`, proje/vault kuralı `Scoped-Rules.md`, tek görevlik düzeltme görev notuna aittir. Önce mevcut kuralı güncelleme/birleştirme olasılığını kontrol et. Otomatik `scan` yalnız aday üretir; genel kural kaydetmez.
