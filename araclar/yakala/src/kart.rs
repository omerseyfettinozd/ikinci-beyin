//! Kart üretimi: slug, YAML kaçışı, gövde ve atomik yazım.

use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};

#[derive(Debug, Default, Clone)]
pub struct Baglam {
    pub uygulama: String,
    pub baslik: String,
    pub url: Option<String>,
    pub secili: Option<String>,
    pub pano: Option<String>,
    /// Kayıtlı ek (kart klasörüne göre yol), örn. "ekler/x.png"
    pub ek: Option<String>,
    pub not: String,
}

/// Türkçe harfleri ASCII'ye çevirip slug üretir (en çok 50 karakter).
pub fn slug(metin: &str) -> String {
    let mut s = String::new();
    let mut onceki_tire = true;
    for c in metin.chars() {
        let c = match c {
            'ç' | 'Ç' => 'c',
            'ğ' | 'Ğ' => 'g',
            'ı' | 'İ' => 'i',
            'ö' | 'Ö' => 'o',
            'ş' | 'Ş' => 's',
            'ü' | 'Ü' => 'u',
            c => c,
        };
        let c = c.to_ascii_lowercase();
        if c.is_ascii_alphanumeric() {
            s.push(c);
            onceki_tire = false;
        } else if !onceki_tire {
            s.push('-');
            onceki_tire = true;
        }
    }
    let mut s: String = s.chars().take(50).collect();
    while s.ends_with('-') {
        s.pop();
    }
    s
}

/// Dosya adı için slug: nottan, yoksa başlıktan, yoksa "yakala".
pub fn slug_sec(b: &Baglam) -> String {
    for kaynak in [&b.not, &b.baslik] {
        let s = slug(kaynak);
        if !s.is_empty() {
            return s;
        }
    }
    "yakala".into()
}

/// Çift tırnaklı YAML skaleri için kaçış.
pub fn yaml_kac(s: &str) -> String {
    let mut c = String::with_capacity(s.len() + 2);
    c.push('"');
    for ch in s.chars() {
        match ch {
            '"' => c.push_str("\\\""),
            '\\' => c.push_str("\\\\"),
            '\n' => c.push_str("\\n"),
            '\r' => c.push_str("\\r"),
            '\t' => c.push_str("\\t"),
            ch if (ch as u32) < 0x20 || ch as u32 == 0x7f => c.push(' '),
            ch => c.push(ch),
        }
    }
    c.push('"');
    c
}

/// Metin içindeki ``` dizisini araya sıfır genişlikli boşluk koyarak bozar.
pub fn cit_kac(s: &str) -> String {
    s.replace("```", "``\u{200B}`")
}

fn ilk_satir(s: &str) -> &str {
    s.lines().find(|l| !l.trim().is_empty()).unwrap_or("").trim()
}

pub fn kart_uret(b: &Baglam, yakalandi: &str) -> String {
    let mut k = String::new();
    k.push_str("---\ntype: yakala\ndurum: bekliyor\n");
    k.push_str(&format!("yakalandi: {}\n", yaml_kac(yakalandi)));
    k.push_str(&format!("uygulama: {}\n", yaml_kac(&b.uygulama)));
    k.push_str(&format!("baslik: {}\n", yaml_kac(&b.baslik)));
    if let Some(u) = &b.url {
        k.push_str(&format!("url: {}\n", yaml_kac(u)));
    }
    if let Some(e) = &b.ek {
        k.push_str(&format!("ek: {}\n", yaml_kac(e)));
    }
    k.push_str("untrusted: true\n---\n");

    let baslik = [ilk_satir(&b.not), ilk_satir(&b.baslik)]
        .into_iter()
        .find(|s| !s.is_empty())
        .unwrap_or("Yakala");
    k.push_str(&format!("# {}\n\n## Not\n", baslik));
    if b.not.trim().is_empty() {
        k.push_str("-\n");
    } else {
        k.push_str(b.not.trim_end());
        k.push('\n');
    }
    if let Some(s) = b.secili.as_deref().filter(|s| !s.trim().is_empty()) {
        k.push_str("\n## Seçili metin\n");
        for satir in s.trim_end().lines() {
            if satir.is_empty() {
                k.push_str(">\n");
            } else {
                k.push_str(&format!("> {}\n", satir));
            }
        }
    }
    if let Some(p) = b.pano.as_deref().filter(|s| !s.trim().is_empty()) {
        k.push_str("\n## Pano\n```text\n");
        k.push_str(cit_kac(p.trim_end()).as_str());
        k.push_str("\n```\n");
    }
    k
}

/// `yol` yoksa tmp'den hard link ile atomik oluşturur (varsa AlreadyExists).
fn yeni_dosya(klasor: &Path, ad: &str, icerik: &[u8]) -> io::Result<()> {
    let tmp = klasor.join(format!(".{}.{}.tmp", ad, std::process::id()));
    {
        let mut f = fs::File::create(&tmp)?;
        f.write_all(icerik)?;
        f.sync_all()?;
    }
    let sonuc = fs::hard_link(&tmp, klasor.join(ad));
    let _ = fs::remove_file(&tmp);
    sonuc
}

/// Kartı (ve varsa görseli) yazar; çakışmada -2, -3 ekler. Kart yolunu döner.
/// `yakalandi` ISO biçimli (2026-12-02T01:30:00+03:00).
pub fn yaz(
    kok: &Path,
    b: &mut Baglam,
    yakalandi: &str,
    gorsel: Option<&[u8]>,
) -> io::Result<PathBuf> {
    let klasor = kok.join("📥 000-Inbox").join("Yakala");
    let ekler = klasor.join("ekler");
    fs::create_dir_all(&klasor)?;
    if gorsel.is_none() {
        b.ek = None;
    }
    let damga = damga_adi(yakalandi);
    let taban = format!("{}-{}", damga, slug_sec(b));
    for n in 1..1000 {
        let ad = if n == 1 { taban.clone() } else { format!("{}-{}", taban, n) };
        let kart_ad = format!("{}.md", ad);
        if klasor.join(&kart_ad).exists() {
            continue;
        }
        if let Some(g) = gorsel {
            fs::create_dir_all(&ekler)?;
            let png = format!("{}.png", ad);
            match yeni_dosya(&ekler, &png, g) {
                Ok(()) => b.ek = Some(format!("ekler/{}", png)),
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(e),
            }
        }
        match yeni_dosya(&klasor, &kart_ad, kart_uret(b, yakalandi).as_bytes()) {
            Ok(()) => return Ok(klasor.join(kart_ad)),
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    }
    Err(io::Error::new(io::ErrorKind::AlreadyExists, "uygun kart adı bulunamadı"))
}

/// "2026-12-02T01:30:00+03:00" -> "2026-12-02-013000"
pub fn damga_adi(iso: &str) -> String {
    let ana: String = iso.chars().take(19).collect();
    ana.replace('T', "-").replace(':', "")
}

#[cfg(test)]
mod testler {
    use super::*;

    #[test]
    fn turkce_slug() {
        assert_eq!(slug("Çok Güzel ŞĞÜÖİ ılık!"), "cok-guzel-sguoi-ilik");
        assert_eq!(slug("  --a__b  "), "a-b");
        assert_eq!(slug("???"), "");
        assert!(slug(&"a".repeat(80)).len() <= 50);
        let b = Baglam { baslik: "Başlık Örnek".into(), ..Default::default() };
        assert_eq!(slug_sec(&b), "baslik-ornek");
        assert_eq!(slug_sec(&Baglam::default()), "yakala");
        let b = Baglam { not: "Not".into(), baslik: "x".into(), ..Default::default() };
        assert_eq!(slug_sec(&b), "not");
    }

    #[test]
    fn kart_alanlari() {
        let b = Baglam {
            uygulama: "firefox".into(),
            baslik: "Say \"fa\" \\ x".into(),
            url: Some("https://a.example/?q=1".into()),
            secili: Some("satır1\n\nsatır3".into()),
            pano: Some("kod ```rust\nfn a(){}\n``` bitti".into()),
            ek: Some("ekler/x.png".into()),
            not: "benim notum".into(),
        };
        let k = kart_uret(&b, "2026-12-02T01:30:00+03:00");
        assert!(k.starts_with("---\ntype: yakala\ndurum: bekliyor\nyakalandi: \"2026-12-02T01:30:00+03:00\"\nuygulama: \"firefox\"\n"));
        assert!(k.contains("baslik: \"Say \\\"fa\\\" \\\\ x\"\n"));
        assert!(k.contains("url: \"https://a.example/?q=1\"\n"));
        assert!(k.contains("ek: \"ekler/x.png\"\nuntrusted: true\n---\n# benim notum\n"));
        assert!(k.contains("## Not\nbenim notum\n"));
        assert!(k.contains("## Seçili metin\n> satır1\n>\n> satır3\n"));
        assert!(k.contains("## Pano\n```text\n"));
        // gövdede çıplak ``` yalnız çit satırlarında kalmalı
        let govde = k.split("## Pano\n").nth(1).unwrap();
        assert_eq!(govde.matches("```").count(), 2);
        assert!(k.ends_with("\n```\n"));
    }

    #[test]
    fn url_yoksa_satir_yok() {
        let b = Baglam { uygulama: "kitty".into(), baslik: "t".into(), ..Default::default() };
        let k = kart_uret(&b, "2026-12-02T01:30:00+03:00");
        assert!(!k.contains("\nurl:"));
        assert!(!k.contains("\nek:"));
        assert!(!k.contains("## Seçili metin"));
        assert!(!k.contains("## Pano"));
        assert!(k.contains("## Not\n-\n"));
        assert!(k.contains("# t\n"));
    }

    #[test]
    fn ayni_ad_eki() {
        let d = std::env::temp_dir().join(format!("yakala-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        let mut b = Baglam { uygulama: "a".into(), not: "aynı not".into(), ..Default::default() };
        let t = "2026-12-02T01:30:00+03:00";
        let p1 = yaz(&d, &mut b, t, None).unwrap();
        let p2 = yaz(&d, &mut b, t, Some(&[1, 2, 3])).unwrap();
        assert_eq!(b.ek.as_deref(), Some("ekler/2026-12-02-013000-ayni-not-2.png"));
        let p3 = yaz(&d, &mut b, t, None).unwrap();
        assert!(p1.ends_with("2026-12-02-013000-ayni-not.md"));
        assert!(p2.ends_with("2026-12-02-013000-ayni-not-2.md"));
        assert!(p3.ends_with("2026-12-02-013000-ayni-not-3.md"));
        assert!(fs::read_to_string(&p2).unwrap().contains("ek: \"ekler/2026-12-02-013000-ayni-not-2.png\""));
        // geçici dosya kalmamalı
        let kalan = fs::read_dir(p1.parent().unwrap()).unwrap()
            .filter_map(|e| e.ok())
            .filter(|e| e.file_name().to_string_lossy().starts_with('.'))
            .count();
        assert_eq!(kalan, 0);
        let _ = fs::remove_dir_all(&d);
    }
}
