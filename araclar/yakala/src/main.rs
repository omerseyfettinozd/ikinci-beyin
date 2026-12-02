//! yakala: ekrandaki bağlamı ikinci beyin gelen kutusuna kart olarak düşürür.

mod dis;
mod firefox;
mod json;
mod kart;
mod lz4;

use dis::{Dis, Gercek};
use kart::Baglam;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;

const METIN_SINIRI: usize = 64 * 1024;

const YARDIM: &str = "yakala: ekrandaki bağlamı ikinci beyin gelen kutusuna kart olarak düşürür.

Kullanım:
  yakala              bağlamı topla, rofi ile not sor, kartı yaz
  yakala --not METIN  rofi göstermeden aynı akış (betik/test için)
  yakala liste        bekleyen kart sayısı ve son 10 kart
  yakala --firefox-url BASLIK
                      tanı: pencere başlığından sekme URL'sini bul, adımları yaz
  yakala --yardim     bu yardım

Kasa: BEYIN_KASA ya da ~/second-brain; kartlar '📥 000-Inbox/Yakala/' altına yazılır.";

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let kod = match args.first().map(|s| s.as_str()) {
        Some("--yardim") | Some("-h") | Some("--help") | Some("yardim") => {
            println!("{}", YARDIM);
            0
        }
        Some("liste") => liste(&kasa_koku()),
        Some("--firefox-url") => match args.get(1) {
            Some(b) => firefox_tani(&home(), b),
            None => {
                eprintln!("yakala: --firefox-url için pencere başlığı gerekli");
                2
            }
        },
        Some("--not") => match args.get(1) {
            Some(n) => yakala(Some(n.clone())),
            None => {
                eprintln!("yakala: --not için metin gerekli");
                2
            }
        },
        None => yakala(None),
        Some(x) => {
            eprintln!("yakala: bilinmeyen argüman '{}'\n\n{}", x, YARDIM);
            2
        }
    };
    std::process::exit(kod);
}

fn home() -> PathBuf {
    PathBuf::from(std::env::var_os("HOME").unwrap_or_default())
}

fn kasa_koku() -> PathBuf {
    match std::env::var_os("BEYIN_KASA") {
        Some(k) if !k.is_empty() => PathBuf::from(k),
        _ => home().join("second-brain"),
    }
}

// ---------- Bağlam toplama ----------

/// Metni sınırlar; kesildiyse işaret ekler.
pub fn sinirla(s: String) -> String {
    if s.len() <= METIN_SINIRI {
        return s;
    }
    let mut son = METIN_SINIRI;
    while !s.is_char_boundary(son) {
        son -= 1;
    }
    format!("{}\n[... kesildi: 64 KB üstü]", &s[..son])
}

fn metin_yap(b: Vec<u8>) -> String {
    String::from_utf8_lossy(&b).into_owned()
}

/// Tek satırlık http(s) adresi ise döner.
pub fn url_mi(s: &str) -> Option<String> {
    let t = s.trim();
    if (t.starts_with("http://") || t.starts_with("https://"))
        && !t.chars().any(|c| c.is_whitespace())
        && t.len() > 8
    {
        Some(t.to_string())
    } else {
        None
    }
}

/// Toplanan ham bağlam; görsel baytları ayrıca tutulur.
pub struct Toplanan {
    pub baglam: Baglam,
    pub gorsel: Option<Vec<u8>>,
    /// Bu yakalamadaki seçim/pano parmak izleri (sonraki yakalamada karşılaştırılır).
    pub izler: Izler,
}

/// Seçim ve pano içeriğinin parmak izi (FNV-1a 64). 0 = boş.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Izler {
    pub secili: u64,
    pub pano: u64,
}

pub fn iz(b: &[u8]) -> u64 {
    if b.is_empty() {
        return 0;
    }
    b.iter().fold(0xcbf29ce484222325u64, |h, &x| (h ^ x as u64).wrapping_mul(0x100000001b3))
}

fn iz_yolu(home: &Path) -> PathBuf {
    let kok = std::env::var_os("XDG_STATE_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home.join(".local/state"));
    kok.join("yakala").join("izler")
}

fn izleri_oku(home: &Path) -> Izler {
    let s = std::fs::read_to_string(iz_yolu(home)).unwrap_or_default();
    let mut v = s.split_whitespace().map(|x| u64::from_str_radix(x, 16).unwrap_or(0));
    Izler { secili: v.next().unwrap_or(0), pano: v.next().unwrap_or(0) }
}

fn izleri_yaz(home: &Path, i: Izler) {
    let yol = iz_yolu(home);
    if let Some(d) = yol.parent() {
        let _ = std::fs::create_dir_all(d);
    }
    let _ = std::fs::write(yol, format!("{:x} {:x}\n", i.secili, i.pano));
}

/// `onceki`: son yakalamanın izleri; değişmeyen seçim/pano (eski kopyalama) karta girmez.
pub fn topla(dis: &dyn Dis, home: &Path, onceki: Izler) -> Toplanan {
    let mut b = Baglam::default();

    // Etkin pencere
    if let Some(c) = dis.calistir("hyprctl", &["activewindow", "-j"]) {
        if let Ok(j) = json::ayristir(&metin_yap(c)) {
            b.uygulama = j.al("class").and_then(|x| x.metin()).unwrap_or("").to_string();
            b.baslik = j.al("title").and_then(|x| x.metin()).unwrap_or("").to_string();
        }
    }

    // wl-paste çağrılarını ve Firefox okumasını paralel yürüt
    let ff = firefox::firefox_mu(&b.uygulama);
    let (secili, pano_turleri, mut gorsel, mut pano_metin, ff_url) = thread::scope(|s| {
        let h_secili = s.spawn(|| {
            dis.calistir("wl-paste", &["--primary", "--no-newline", "--type", "text"])
                .map(metin_yap)
                .filter(|t| !t.trim().is_empty())
        });
        let h_pano = s.spawn(|| {
            let turler = dis.calistir("wl-paste", &["--list-types"]).map(metin_yap).unwrap_or_default();
            let png = turler.lines().any(|l| l.trim() == "image/png");
            if png {
                let g = dis.calistir("wl-paste", &["--type", "image/png"]).filter(|g| !g.is_empty());
                (turler, g, None)
            } else {
                let m = dis
                    .calistir("wl-paste", &["--no-newline", "--type", "text"])
                    .map(metin_yap)
                    .filter(|t| !t.trim().is_empty());
                (turler, None, m)
            }
        });
        let url = if ff { firefox_url(home, &b.baslik) } else { None };
        let secili = h_secili.join().unwrap_or(None);
        let (turler, g, m) = h_pano.join().unwrap_or_default();
        (secili, turler, g, m, url)
    });
    let _ = pano_turleri;

    if gorsel.as_ref().is_some_and(|g| g.is_empty()) {
        gorsel = None;
    }
    let izler = Izler {
        secili: secili.as_deref().map(|t| iz(t.as_bytes())).unwrap_or(0),
        pano: match (&gorsel, &pano_metin) {
            (Some(g), _) => iz(g),
            (None, Some(m)) => iz(m.as_bytes()),
            _ => 0,
        },
    };
    let mut secili = secili;
    if izler.secili != 0 && izler.secili == onceki.secili {
        secili = None;
    }
    if izler.pano != 0 && izler.pano == onceki.pano {
        gorsel = None;
        pano_metin = None;
    }
    // Pano metni seçimle aynıysa tekrar yazma
    if let (Some(p), Some(s)) = (&pano_metin, &secili) {
        if p.trim() == s.trim() {
            pano_metin = None;
        }
    }
    b.url = ff_url
        .or_else(|| secili.as_deref().and_then(url_mi))
        .or_else(|| pano_metin.as_deref().and_then(url_mi));
    b.secili = secili.map(sinirla);
    b.pano = pano_metin.map(sinirla);
    Toplanan { baglam: b, gorsel, izler }
}

/// Tanı: URL zincirinin her adımını yazar; başarıda 0, ilk kopuşta 1 döner.
fn firefox_tani(home: &Path, pencere_basligi: &str) -> i32 {
    let Some(yol) = firefox::recovery_yolu(home) else {
        eprintln!("profil/recovery.jsonlz4 bulunamadı");
        return 1;
    };
    println!("dosya: {}", yol.display());
    let ham = match std::fs::read(&yol) {
        Ok(h) => h,
        Err(e) => { eprintln!("okunamadı: {}", e); return 1; }
    };
    let acik = match lz4::mozlz4_ac(&ham) {
        Ok(a) => a,
        Err(e) => { eprintln!("mozlz4 açılamadı: {}", e); return 1; }
    };
    println!("açıldı: {} -> {} bayt", ham.len(), acik.len());
    let j = match std::str::from_utf8(&acik).map_err(|e| e.to_string()).and_then(|m| json::ayristir(m)) {
        Ok(j) => j,
        Err(e) => { eprintln!("JSON ayrıştırılamadı: {}", e); return 1; }
    };
    match firefox::url_bul(&j, pencere_basligi) {
        Some(u) => { println!("url: {}", u); 0 }
        None => { eprintln!("başlığa uyan sekme yok: {}", firefox::baslik_siyir(pencere_basligi)); 1 }
    }
}

fn firefox_url(home: &Path, pencere_basligi: &str) -> Option<String> {
    let yol = firefox::recovery_yolu(home)?;
    let ham = std::fs::read(yol).ok()?;
    let acik = lz4::mozlz4_ac(&ham).ok()?;
    let j = json::ayristir(std::str::from_utf8(&acik).ok()?).ok()?;
    firefox::url_bul(&j, pencere_basligi)
}

// ---------- Arayüz ----------

fn pango_kac(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

fn kisalt(s: &str, n: usize) -> String {
    let tek: String = s.split_whitespace().collect::<Vec<_>>().join(" ");
    if tek.chars().count() > n {
        format!("{}…", tek.chars().take(n).collect::<String>())
    } else {
        tek
    }
}

pub fn onizleme(t: &Toplanan) -> String {
    let b = &t.baglam;
    let mut p: Vec<String> = Vec::new();
    if !b.baslik.is_empty() {
        p.push(kisalt(&b.baslik, 120));
    }
    if let Some(u) = &b.url {
        p.push(kisalt(u, 120));
    }
    if let Some(s) = &b.secili {
        p.push(kisalt(s, 120));
    }
    if t.gorsel.is_some() {
        p.push("görsel".into());
    }
    pango_kac(&p.join("\n"))
}

enum Soru {
    Not(String),
    Iptal,
    Yok,
}

fn calistir_sor(program: &str, args: &[&str], iptal_kodu: i32) -> Option<Soru> {
    let c = Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
        .ok()?;
    match c.status.code() {
        Some(0) => Some(Soru::Not(
            String::from_utf8_lossy(&c.stdout).trim_end_matches(['\n', '\r']).to_string(),
        )),
        Some(k) if k == iptal_kodu => Some(Soru::Iptal),
        _ => None, // çöktü / başka hata: sıradaki arayüzü dene
    }
}

fn not_sor(onizleme: &str) -> Soru {
    let tema = home().join(".config/rofi/config.rasi");
    let tema = tema.to_string_lossy().into_owned();
    if let Some(s) = calistir_sor(
        "rofi",
        &[
            "-dmenu", "-p", "Yakala", "-theme", &tema, "-mesg", onizleme, "-l", "0",
            // Tema yer tutucusu uygulama menüsünden ("uygulama ara..."); burada not istenir.
            "-theme-str",
            "entry { placeholder: \"not yaz (boş da olur) · Enter kaydet · Esc vazgeç\"; }",
        ],
        1,
    ) {
        return s;
    }
    if let Some(s) = calistir_sor("zenity", &["--entry", "--title", "Yakala", "--text", onizleme], 1) {
        return s;
    }
    Soru::Yok
}

// ---------- Akış ----------

fn simdi(dis: &dyn Dis) -> String {
    if let Some(c) = dis.calistir("date", &["+%Y-%m-%dT%H:%M:%S%:z"]) {
        let s = metin_yap(c).trim().to_string();
        if s.len() == 25 && s.as_bytes()[10] == b'T' {
            return s;
        }
    }
    utc_simdi()
}

/// `date` yoksa UTC yedeği (std ile).
fn utc_simdi() -> String {
    let sn = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0) as i64;
    let (g, kalan) = (sn.div_euclid(86400), sn.rem_euclid(86400));
    // Howard Hinnant'ın civil_from_days algoritması
    let z = g + 719468;
    let era = z.div_euclid(146097);
    let doe = z.rem_euclid(146097);
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let gun = doy - (153 * mp + 2) / 5 + 1;
    let ay = if mp < 10 { mp + 3 } else { mp - 9 };
    let yil = yoe + era * 400 + i64::from(ay <= 2);
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}+00:00",
        yil,
        ay,
        gun,
        kalan / 3600,
        kalan % 3600 / 60,
        kalan % 60
    )
}

fn bildir(dis: &dyn Dis, b: &Baglam) {
    let ozet = [kisalt(&b.not, 80), kisalt(&b.baslik, 80), b.url.clone().unwrap_or_default()]
        .into_iter()
        .find(|s| !s.is_empty())
        .unwrap_or_else(|| "kart eklendi".into());
    let _ = dis.calistir("notify-send", &["-a", "Yakala", "Yakalandı", &ozet]);
}

fn yakala(not: Option<String>) -> i32 {
    let dis = Gercek;
    let ev = home();
    let mut t = topla(&dis, &ev, izleri_oku(&ev));
    let not = match not {
        Some(n) => n,
        None => match not_sor(&onizleme(&t)) {
            Soru::Not(n) => n,
            Soru::Iptal => return 0,
            Soru::Yok => {
                eprintln!("yakala: rofi/zenity bulunamadı, notsuz yakalanıyor");
                String::new()
            }
        },
    };
    t.baglam.not = not.trim().to_string();
    let zaman = simdi(&dis);
    match kart::yaz(&kasa_koku(), &mut t.baglam, &zaman, t.gorsel.as_deref()) {
        Ok(yol) => {
            izleri_yaz(&ev, t.izler);
            println!("{}", yol.display());
            bildir(&dis, &t.baglam);
            0
        }
        Err(e) => {
            eprintln!("yakala: kart yazılamadı: {}", e);
            let _ = dis.calistir("notify-send", &["-a", "Yakala", "Yakalama başarısız", &e.to_string()]);
            1
        }
    }
}

fn liste(kok: &Path) -> i32 {
    let klasor = kok.join("📥 000-Inbox").join("Yakala");
    let mut adlar: Vec<String> = match std::fs::read_dir(&klasor) {
        Ok(d) => d
            .filter_map(|e| e.ok())
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .filter(|a| a.ends_with(".md") && !a.starts_with('.'))
            .collect(),
        Err(_) => Vec::new(),
    };
    adlar.sort();
    let bekleyen = adlar
        .iter()
        .filter(|a| {
            std::fs::read_to_string(klasor.join(a))
                .map(|i| {
                    i.lines()
                        .take(12)
                        .any(|l| matches!(l.trim(), "durum: bekliyor" | "durum: \"bekliyor\""))
                })
                .unwrap_or(false)
        })
        .count();
    println!("bekliyor: {} (toplam kart: {})", bekleyen, adlar.len());
    for a in adlar.iter().rev().take(10) {
        println!("{}", a);
    }
    0
}

#[cfg(test)]
mod testler {
    use super::*;

    struct Taklit;
    impl Dis for Taklit {
        fn calistir(&self, program: &str, args: &[&str]) -> Option<Vec<u8>> {
            match (program, args.first().copied()) {
                ("hyprctl", _) => Some(br#"{"class":"kitty","title":"bir & <b>"}"#.to_vec()),
                ("wl-paste", Some("--primary")) => Some(b"https://x.example/a".to_vec()),
                ("wl-paste", Some("--list-types")) => Some(b"text/plain\nUTF8_STRING\n".to_vec()),
                ("wl-paste", Some("--no-newline")) => Some(b"https://x.example/a".to_vec()),
                _ => None,
            }
        }
    }

    #[test]
    fn topla_taklit() {
        let t = topla(&Taklit, Path::new("/yok"), Izler::default());
        assert_eq!(t.baglam.uygulama, "kitty");
        assert_eq!(t.baglam.url.as_deref(), Some("https://x.example/a"));
        assert_eq!(t.baglam.secili.as_deref(), Some("https://x.example/a"));
        assert!(t.baglam.pano.is_none(), "pano seçimle aynıysa yazılmaz");
        assert!(t.gorsel.is_none());
        let o = onizleme(&t);
        assert!(o.contains("bir &amp; &lt;b&gt;"));
    }

    #[test]
    fn degismeyen_pano_ve_secim_tekrar_girmez() {
        let ilk = topla(&Taklit, Path::new("/yok"), Izler::default());
        assert!(ilk.baglam.secili.is_some());
        let ikinci = topla(&Taklit, Path::new("/yok"), ilk.izler);
        assert!(ikinci.baglam.secili.is_none(), "aynı seçim ikinci kez girmemeli");
        assert!(ikinci.baglam.pano.is_none());
        assert!(ikinci.baglam.url.is_none(), "eski panodan URL türetilmemeli");
        assert_eq!(ikinci.izler, ilk.izler);
        assert_eq!(iz(b""), 0);
        assert_ne!(iz(b"a"), iz(b"b"));
    }

    #[test]
    fn kesme_ve_url() {
        let uzun = "ş".repeat(METIN_SINIRI);
        let s = sinirla(uzun);
        assert!(s.contains("kesildi"));
        assert!(s.len() < METIN_SINIRI + 100);
        assert_eq!(sinirla("kısa".into()), "kısa");
        assert!(url_mi("https://a.b/c").is_some());
        assert!(url_mi("https://a.b c").is_none());
        assert!(url_mi("ftp://a").is_none());
        assert!(url_mi("https://a\nhttps://b").is_none());
    }

    #[test]
    fn utc_yedegi_bicimi() {
        let s = utc_simdi();
        assert_eq!(s.len(), 25);
        assert!(s.ends_with("+00:00"));
    }
}
