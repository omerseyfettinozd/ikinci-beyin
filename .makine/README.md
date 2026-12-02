# Makine yedeği ve geri kurulum

Bilgisayara bir şey olursa ikinci beyin ve çalışma ortamı bu depodan geri gelir.

- `yedekle.sh` — Claude/Gemini ayarları, skill'ler, hafıza, systemd birimleri, git dışı kişisel veriler ve proje listesi `.makine/veri/` altına kopyalanır. Sırlar maskelenir (`sir-temizle.py`), sohbet kayıtları ve oturum belirteçleri alınmaz.
- `otomatik-yedek.sh` — kasanın o anki tam hali (commitlenmemiş dosyalar dahil) `yedek/otomatik` dalına itilir; `main`'e dokunulmaz, itmeden önce sır taraması yapılır. `ikinci-beyin-uzak-yedek.timer` her gün 21:30'da çalıştırır (`install_automation.py --install`). Son durum: `.claude/scripts/.state/uzak-yedek.json`.
- `geri-kur.sh` — yeni makinede:

```bash
git clone git@github.com:<kullanici>/<gizli-kasa-deposu>.git ~/second-brain
~/second-brain/.makine/geri-kur.sh            # plan
~/second-brain/.makine/geri-kur.sh --uygula   # uygula
```

Önce SSH anahtarı ve `gh auth login` gerekir. Elle kalanlar: Claude/agy/gh oturumları, maskeli sırlar (parola yöneticisinden), `~/dotfiles/install.sh`.
