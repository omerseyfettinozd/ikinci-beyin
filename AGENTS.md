# İkinci Beyin — ortak hafıza yönlendiricisi

Ortak davranışların tek kaynağı `🔮 850-Companion/Kurallar.md`; proje ve görev kuralları `🔮 850-Companion/Scoped-Rules.md` içindedir. SessionStart kancası ortak kuralları yükler; aynı dosyaları tekrar okuma.

## Göreve göre rota

| İhtiyaç | Kaynak |
| --- | --- |
| Proje işi | `300-Projects/<proje>.md` ve yalnız ilgili modül notu; kod gerçeği güncel repodan doğrulanır |
| Geçmiş karar/oturum | `python3 .claude/scripts/memory_search.py "kelimeler" --json --limit 5`; ilgili kaynak notu aç |
| Devam/devir | `🔮 850-Companion/Last-Session.md`, `Threads.md` |
| Son oturumda ne değişti / geri alma | `python3 echo.py makbuz --plan` |
| Bugün ne yapalım | `gunluk-triyaj` skill'i (`.claude/scripts/triyaj.py`) |
| Not + kod bağlamı | `python3 .claude/scripts/agent_context.py "görev" --project <proje>`; kayıtlı proje klasöründe parametresiz |
| Kendin hakkında | `🔮 850-Companion/Profil.md` |
| Bilgi | `knowledge/`, `🧠 500-Knowledge/` |
| Yeni not | `📋 Templates/Note.md`; frontmatter düzenini koru |

## Kayıt

Önemli değişiklikte ilgili proje notunu ve `Last-Session.md` devrini güncelle; `Journal.md`'ye yalnız kalıcı karar/önemli olay ekle. Makine özetlerini ve üretilen kuyrukları (Action-Queue, Open-Loops, Memory-*) elle yeniden yazma.

Projeler `.claude/config/hybrid-projects.json` içinde tanımlanır; makine yolları `python3 .claude/scripts/project_registry.py register --project <kimlik> --checkout <kök>` ile yerel (git dışı) kaydedilir.
