//! Firefox profili bulma ve sessionstore'dan sekme eşleştirme.

use crate::json::Json;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq)]
pub struct Sekme {
    pub url: String,
    pub baslik: String,
}

/// Pencere sınıfı Firefox mu?
pub fn firefox_mu(sinif: &str) -> bool {
    let s = sinif.to_lowercase();
    s == "firefox" || s == "org.mozilla.firefox"
}

/// Pencere başlığındaki tarayıcı ekini sıyırır.
pub fn baslik_siyir(b: &str) -> String {
    let mut s = b.trim().to_string();
    for ek in [
        " — Mozilla Firefox",
        " - Mozilla Firefox",
        " — Mozilla Firefox (Private Browsing)",
        " — Private Browsing",
        " - Private Browsing",
    ] {
        // ek birden çok kez gelebilir ("... — Private Browsing" önce, sonra Firefox)
        while let Some(k) = s.strip_suffix(ek) {
            s = k.trim_end().to_string();
        }
    }
    // "X — Mozilla Firefox — Private Browsing" sırası
    for ek in [" — Mozilla Firefox", " - Mozilla Firefox"] {
        if let Some(k) = s.strip_suffix(ek) {
            s = k.trim_end().to_string();
        }
    }
    s
}

fn ini_bolumler(ini: &str) -> Vec<(String, Vec<(String, String)>)> {
    let mut v: Vec<(String, Vec<(String, String)>)> = Vec::new();
    for satir in ini.lines() {
        let s = satir.trim();
        if let Some(ad) = s.strip_prefix('[').and_then(|x| x.strip_suffix(']')) {
            v.push((ad.to_string(), Vec::new()));
        } else if let Some((k, d)) = s.split_once('=') {
            if let Some(son) = v.last_mut() {
                son.1.push((k.trim().to_string(), d.trim().to_string()));
            }
        }
    }
    v
}

fn ini_al<'a>(b: &'a [(String, String)], anahtar: &str) -> Option<&'a str> {
    b.iter().find(|(k, _)| k == anahtar).map(|(_, d)| d.as_str())
}

/// profiles.ini içinden varsayılan profil klasörünü çözer.
pub fn varsayilan_profil(kok: &Path, ini: &str) -> Option<PathBuf> {
    let b = ini_bolumler(ini);
    let coz = |yol: &str, goreli: bool| -> PathBuf {
        if goreli && !yol.starts_with('/') {
            kok.join(yol)
        } else {
            PathBuf::from(yol)
        }
    };
    // Önce [Install*] Default=
    for (ad, kv) in &b {
        if ad.starts_with("Install") {
            if let Some(y) = ini_al(kv, "Default") {
                return Some(coz(y, true));
            }
        }
    }
    // Sonra Default=1 olan [Profile*]
    for (ad, kv) in &b {
        if ad.starts_with("Profile") && ini_al(kv, "Default") == Some("1") {
            if let Some(y) = ini_al(kv, "Path") {
                return Some(coz(y, ini_al(kv, "IsRelative") != Some("0")));
            }
        }
    }
    None
}

/// Profil kökleri sırayla denenir; bulunan profilin recovery.jsonlz4 yolunu döner.
pub fn recovery_yolu(home: &Path) -> Option<PathBuf> {
    for kok in [home.join(".config/mozilla/firefox"), home.join(".mozilla/firefox")] {
        let Ok(ini) = std::fs::read_to_string(kok.join("profiles.ini")) else { continue };
        if let Some(p) = varsayilan_profil(&kok, &ini) {
            let r = p.join("sessionstore-backups/recovery.jsonlz4");
            if r.is_file() {
                return Some(r);
            }
        }
    }
    None
}

/// Sessionstore JSON'undaki tüm pencereler: (sekmeler, seçili sekme indeksi 0 tabanlı).
fn pencereler(kok: &Json) -> Vec<(Vec<Sekme>, Option<usize>)> {
    let mut cikti = Vec::new();
    let Some(ws) = kok.al("windows").and_then(|w| w.dizi()) else { return cikti };
    for w in ws {
        let mut sekmeler = Vec::new();
        for t in w.al("tabs").and_then(|x| x.dizi()).unwrap_or(&[]) {
            let girdiler = t.al("entries").and_then(|e| e.dizi()).unwrap_or(&[]);
            let idx = t.al("index").and_then(|i| i.sayi()).unwrap_or(1.0) as usize;
            let g = girdiler.get(idx.saturating_sub(1)).or_else(|| girdiler.last());
            let (url, baslik) = match g {
                Some(g) => (
                    g.al("url").and_then(|u| u.metin()).unwrap_or("").to_string(),
                    g.al("title").and_then(|u| u.metin()).unwrap_or("").to_string(),
                ),
                None => (String::new(), String::new()),
            };
            sekmeler.push(Sekme { url, baslik });
        }
        let secili = w
            .al("selected")
            .and_then(|s| s.sayi())
            .map(|s| (s as usize).saturating_sub(1));
        cikti.push((sekmeler, secili));
    }
    cikti
}

/// Pencere başlığına birebir uyan sekmenin URL'si; yoksa etkin sekmenin URL'si.
pub fn url_bul(kok: &Json, pencere_basligi: &str) -> Option<String> {
    let aranan = baslik_siyir(pencere_basligi);
    let pen = pencereler(kok);
    let gecerli = |u: &str| !u.is_empty() && u != "about:blank";
    if !aranan.is_empty() {
        for (sekmeler, _) in &pen {
            if let Some(s) = sekmeler.iter().find(|s| s.baslik == aranan && gecerli(&s.url)) {
                return Some(s.url.clone());
            }
        }
    }
    for (sekmeler, secili) in &pen {
        if let Some(s) = secili.and_then(|i| sekmeler.get(i)) {
            if gecerli(&s.url) {
                return Some(s.url.clone());
            }
        }
    }
    None
}

#[cfg(test)]
mod testler {
    use super::*;
    use crate::json::ayristir;

    const SAHTE: &str = r#"{"windows":[{"selected":2,"tabs":[
        {"index":2,"entries":[{"url":"https://eski.example/","title":"Eski"},{"url":"https://bir.example/a","title":"Birinci Sayfa"}]},
        {"index":1,"entries":[{"url":"https://iki.example/","title":"İkinci \"Sayfa\""}]}
    ]}]}"#;

    #[test]
    fn baslik_eslesmesi() {
        let j = ayristir(SAHTE).unwrap();
        assert_eq!(url_bul(&j, "Birinci Sayfa — Mozilla Firefox").as_deref(), Some("https://bir.example/a"));
        assert_eq!(url_bul(&j, "Birinci Sayfa - Mozilla Firefox").as_deref(), Some("https://bir.example/a"));
        assert_eq!(
            url_bul(&j, "İkinci \"Sayfa\" — Mozilla Firefox — Private Browsing").as_deref(),
            Some("https://iki.example/")
        );
    }

    #[test]
    fn selected_yedegi() {
        let j = ayristir(SAHTE).unwrap();
        // başlık eşleşmezse selected=2 -> ikinci sekme
        assert_eq!(url_bul(&j, "Bambaşka — Mozilla Firefox").as_deref(), Some("https://iki.example/"));
        assert_eq!(url_bul(&j, "").as_deref(), Some("https://iki.example/"));
        let bos = ayristir(r#"{"windows":[]}"#).unwrap();
        assert_eq!(url_bul(&bos, "x"), None);
    }

    #[test]
    fn siyirma() {
        assert_eq!(baslik_siyir("Foo — Mozilla Firefox"), "Foo");
        assert_eq!(baslik_siyir("Foo - Mozilla Firefox"), "Foo");
        assert_eq!(baslik_siyir("Foo — Mozilla Firefox — Private Browsing"), "Foo");
        assert_eq!(baslik_siyir("Foo — Private Browsing"), "Foo");
        assert_eq!(baslik_siyir("Foo"), "Foo");
    }

    #[test]
    fn profil_ini() {
        let kok = Path::new("/k");
        let ini = "[Profile0]\nName=a\nIsRelative=1\nPath=a.default\n\n[Profile1]\nName=b\nIsRelative=1\nPath=b.rel\nDefault=1\n\n[Install4F96]\nDefault=Profiles/x.default-release\nLocked=1\n";
        assert_eq!(varsayilan_profil(kok, ini), Some(PathBuf::from("/k/Profiles/x.default-release")));
        let ini2 = "[Profile0]\nIsRelative=0\nPath=/abs/p\nDefault=1\n";
        assert_eq!(varsayilan_profil(kok, ini2), Some(PathBuf::from("/abs/p")));
        assert_eq!(varsayilan_profil(kok, "[General]\nx=1\n"), None);
    }
}
