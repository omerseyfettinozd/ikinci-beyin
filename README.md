# İkinci Beyin

Yapay zekâ ajanların için ortak, kalıcı hafıza: yerel bir Markdown (Obsidian) kasası + oturum kancaları + küçük, deterministik betikler. Claude Code, Gemini/Antigravity (`agy`) ve Codex aynı kurallara, proje notlarına ve oturum devrine ulaşır; bir oturumda alınan karar ertesi gün başka bir ajanda kaybolmaz.

Yerel model çalıştırmaz; muhakemeyi ajanın kendisi yapar. Betikler hızlıdır (oturum açılışı ~0,2 sn) ve 1000+ testle korunur.

*English: a persistent, shared memory for AI coding agents (Claude Code, Gemini/Antigravity, Codex) built on a local Markdown vault, session hooks and small deterministic scripts. Docs are in Turkish; the code is plain Python/Bash.*

## Ne yapar

- **Oturum açılışı:** ortak kurallar, (istenirse) son oturum devri ve proje bağlamı ajana kısa bir çekirdek olarak yüklenir.
- **Oturum kapanışı:** konuşma özetlenip `daily/` günlüğüne yazılır; kararlar, görevler ve açık sorular kuyruklara (`🔮 850-Companion/Action-Queue.md`, `Open-Loops.md`) ayrılır. Başsız ajan çağrıları (`claude -p`, `agy -p`) ve "onaylıyor mu?" türü konuşma içi sorular kuyruğa girmez; eski maddeler 14/30 günde kendiliğinden emekli olur (silinmez).
- **Oturum makbuzu:** her oturumda değişen dosyalar ve commitler kaydedilir, geri alma planı önerilir (`python3 echo.py makbuz --plan`).
- **Arama ve bağlam:** `memory_search.py` (FTS), `agent_context.py` (proje notu + kod grafı), proje klasöründen parametresiz.
- **"Bugün ne yapalım?":** `triyaj.py` git depolarındaki yarım işi, son oturumları ve kuyruğu tek bakışta özetler; `gunluk-triyaj` skill'i 3 öneri çıkarır.
- **Yakala:** ekrandaki bağlamı (pencere, Firefox URL'si, seçili metin, pano) tek kısayolla gelen kutusuna kart olarak düşürür (`araclar/yakala`, Rust).
- **Bakım ve yedek:** systemd zamanlayıcılarıyla kuyruk bakımı, yerel doğrulanmış yedek, isteğe bağlı gizli GitHub yedeği ve tek komutluk geri kurulum (`.makine/`).

## Gereksinimler

Linux (Windows için PowerShell kancaları da var, daha az sınanmıştır), Python 3.11+, Git. İsteğe bağlı: Obsidian, Claude Code, Antigravity CLI (`agy`), Codex, systemd, Rust (Yakala için).

## Kurulum

```bash
git clone https://github.com/<kullanici>/ikinci-beyin.git ~/second-brain
cd ~/second-brain
./kur.sh --test          # ajan bağlantıları + proje kaydı + testler
./kur.sh --otomasyon     # isteğe bağlı: systemd zamanlayıcıları
```

Sonra Claude Code'u bu klasörde aç. Başka klasörlerde de kullanmak için `~/.claude/CLAUDE.md`'ye kasanın yolunu ve yönlendiriciyi (`CLAUDE.md`) yaz; `kur.sh` sonunda örneği gösterir.

İlk iş olarak doldur: `🔮 850-Companion/Core.md` (kendin), `Kurallar.md` (ajandan beklediklerin), `Scoped-Rules.md` (projeye özel kurallar). Projelerini `.claude/config/hybrid-projects.json`'a ekleyip `project_registry.py register` ile kaydet.

## Klasör düzeni

| Klasör | İçerik |
| --- | --- |
| `🔮 850-Companion/` | Kurallar, profil, oturum devri, kuyruklar, kayıt defteri |
| `300-Projects/` | Proje notları (proje başına bir ana not) |
| `daily/` | Otomatik oturum özetleri |
| `knowledge/`, `🧠 500-Knowledge/` | Kavramlar ve bilgi notları |
| `📥 000-Inbox/` | Gelen kutusu (Yakala kartları) |
| `📦 900-Archive/` | Arşiv (emekli devirler, işlenmiş kartlar) |
| `.claude/` | Kancalar, betikler, skill'ler, ayarlar |
| `.makine/` | Gizli yedek ve geri kurulum betikleri |

## Skill'ler

`beyin-doktor` (sağlık denetimi), `gunluk-triyaj` (bugün ne yapalım), `ruya` (kuyruk gürültüsünü ayıkla), `yakala-isle` (yakalanan kartları işle), `veri-cek` (ChatGPT/Gemini/Claude'un seni tanıdığı bilgileri turlarla kasaya taşı), `learn` (kalıcı kural kaydet), `goal` (oturum hedefi), `boost` (kod indeksini yenile), `gecmis-import` (sohbet arşivi içe aktar).

## Gizli yedek (isteğe bağlı)

Kasanı **gizli** bir GitHub deposuna it; `.makine/` betikleri bilgisayarına bir şey olursa her şeyin kaldığı yerden devam etmesini sağlar:

- `otomatik-yedek.sh` kasanın o anki tam halini (commitlenmemiş işler, Claude/Gemini ayarları, skill'ler, ajan hafızası, proje listesi ve projelerdeki yarım iş dahil) `yedek/otomatik` dalına iter; `main`'e dokunmaz. Sırlar maskelenir, itmeden önce sır taraması yapılır.
- `geri-kur.sh --uygula` yeni makinede hepsini yerine koyar ve projeleri klonlar.

Bu yedeği **asla açık depoya itme**: içinde kişisel notların ve ajan hafızan vardır.

## Testler

```bash
cd .claude/scripts && python3 -m unittest discover -p 'test_*.py'
python3 echo.py verify    # testleri koşup test makbuzunu yeniler
```

## Lisans ve teşekkür

MIT. Motor, [avenoxai/avenoxbeyin](https://github.com/avenoxai/avenoxbeyin) (MIT, © 2026 Avenox) v2.3 üzerine kurulup genişletildi.
