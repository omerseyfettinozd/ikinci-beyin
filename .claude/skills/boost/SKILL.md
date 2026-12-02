---
name: boost
description: Seçilen projenin kod indeksini yeniler ve ayrıntılı bağlam üretir. /boost veya kod indeksini yenileme istendiğinde kullan.
---

# Turbo Bağlam Takviyesi (/boost)

Bu yetenek, sıfır yerel model (LLM) yüküyle ve tamamen deterministik Python scriptleri ile mevcut projenin en taze kod indeksini çıkarır ve ajanın zihnini ilgili proje bağlamıyla hazırlar.

## Nasıl Çalıştırılır

Aşağıdaki komutu vault kökünde veya proje dizininde çalıştır:

```bash
python3 .claude/scripts/ai_context.py --boost
```

Eğer spesifik bir proje hedefleniyorsa:

```bash
python3 .claude/scripts/ai_context.py --project "Proje-Adi" --boost
```

## Ne Yapar
1. `project_indexer.py` ile projenin tüm kaynak kodlarını tarar, SHA-256 hashlerini ve sembollerini günceller.
2. `300-Projects/<Proje>-Code-Index.md` dosyasını otomatik tazeler.
3. Projeye ait tüm MADR mimari kararlarını (ADR) ve ilgili modül notlarını toplar.
4. Son oturum devir kartını ve aktif hedefleri tek bir kompakt bağlam bloğu olarak sunar.
