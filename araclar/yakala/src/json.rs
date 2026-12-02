//! Küçük, özyinelemeli JSON değer ayrıştırıcı (yalnız std).

#[derive(Debug, Clone, PartialEq)]
pub enum Json {
    Null,
    Bool(bool),
    Num(f64),
    Str(String),
    Arr(Vec<Json>),
    Obj(Vec<(String, Json)>),
}

/// Özyineleme derinliği sınırı (yığın taşmasın).
const DERINLIK: usize = 200;

impl Json {
    pub fn al(&self, anahtar: &str) -> Option<&Json> {
        match self {
            Json::Obj(v) => v.iter().find(|(k, _)| k == anahtar).map(|(_, d)| d),
            _ => None,
        }
    }
    pub fn dizi(&self) -> Option<&[Json]> {
        match self {
            Json::Arr(v) => Some(v),
            _ => None,
        }
    }
    pub fn metin(&self) -> Option<&str> {
        match self {
            Json::Str(s) => Some(s),
            _ => None,
        }
    }
    pub fn sayi(&self) -> Option<f64> {
        match self {
            Json::Num(n) => Some(*n),
            _ => None,
        }
    }
}

pub fn ayristir(metin: &str) -> Result<Json, String> {
    let mut a = Ayristirici { b: metin.as_bytes(), s: metin, i: 0 };
    let d = a.deger(0)?;
    a.bosluk();
    if a.i != a.b.len() {
        return Err(a.hata("değerden sonra artık veri"));
    }
    Ok(d)
}

struct Ayristirici<'a> {
    b: &'a [u8],
    s: &'a str,
    i: usize,
}

impl<'a> Ayristirici<'a> {
    fn hata(&self, m: &str) -> String {
        format!("JSON hatası ({}. bayt): {}", self.i, m)
    }

    fn bosluk(&mut self) {
        while let Some(&c) = self.b.get(self.i) {
            if c == b' ' || c == b'\n' || c == b'\r' || c == b'\t' {
                self.i += 1;
            } else {
                break;
            }
        }
    }

    fn deger(&mut self, derinlik: usize) -> Result<Json, String> {
        if derinlik > DERINLIK {
            return Err(self.hata("çok derin iç içelik"));
        }
        self.bosluk();
        match self.b.get(self.i) {
            None => Err(self.hata("beklenmedik son")),
            Some(b'{') => self.nesne(derinlik),
            Some(b'[') => self.dizi(derinlik),
            Some(b'"') => Ok(Json::Str(self.metin()?)),
            Some(b't') => self.sabit("true", Json::Bool(true)),
            Some(b'f') => self.sabit("false", Json::Bool(false)),
            Some(b'n') => self.sabit("null", Json::Null),
            Some(b'-') | Some(b'0'..=b'9') => self.sayi(),
            Some(_) => Err(self.hata("beklenmeyen karakter")),
        }
    }

    fn sabit(&mut self, ad: &str, d: Json) -> Result<Json, String> {
        if self.b[self.i..].starts_with(ad.as_bytes()) {
            self.i += ad.len();
            Ok(d)
        } else {
            Err(self.hata("geçersiz sabit"))
        }
    }

    fn rakamlar(&mut self) -> usize {
        let bas = self.i;
        while matches!(self.b.get(self.i), Some(b'0'..=b'9')) {
            self.i += 1;
        }
        self.i - bas
    }

    fn sayi(&mut self) -> Result<Json, String> {
        let bas = self.i;
        if self.b.get(self.i) == Some(&b'-') {
            self.i += 1;
        }
        if self.b.get(self.i) == Some(&b'0') {
            self.i += 1;
        } else if self.rakamlar() == 0 {
            return Err(self.hata("sayıda rakam yok"));
        }
        if self.b.get(self.i) == Some(&b'.') {
            self.i += 1;
            if self.rakamlar() == 0 {
                return Err(self.hata("kesirde rakam yok"));
            }
        }
        if matches!(self.b.get(self.i), Some(b'e') | Some(b'E')) {
            self.i += 1;
            if matches!(self.b.get(self.i), Some(b'+') | Some(b'-')) {
                self.i += 1;
            }
            if self.rakamlar() == 0 {
                return Err(self.hata("üstte rakam yok"));
            }
        }
        self.s[bas..self.i]
            .parse::<f64>()
            .map(Json::Num)
            .map_err(|_| self.hata("sayı okunamadı"))
    }

    fn hex4(&mut self) -> Result<u32, String> {
        if self.i + 4 > self.b.len() {
            return Err(self.hata("\\u yarım"));
        }
        let mut v = 0u32;
        for k in 0..4 {
            let d = (self.b[self.i + k] as char)
                .to_digit(16)
                .ok_or_else(|| self.hata("\\u'da geçersiz onaltılık"))?;
            v = v * 16 + d;
        }
        self.i += 4;
        Ok(v)
    }

    fn metin(&mut self) -> Result<String, String> {
        self.i += 1; // açılış tırnağı
        let mut cikti = String::new();
        loop {
            // Kaçışsız çalışmayı toplu kopyala (ASCII sınırında durduğu için geçerli UTF-8 sınırı)
            let bas = self.i;
            while let Some(&c) = self.b.get(self.i) {
                if c == b'"' || c == b'\\' || c < 0x20 {
                    break;
                }
                self.i += 1;
            }
            cikti.push_str(&self.s[bas..self.i]);
            match self.b.get(self.i) {
                None => return Err(self.hata("kapanmamış dize")),
                Some(b'"') => {
                    self.i += 1;
                    return Ok(cikti);
                }
                Some(b'\\') => {
                    self.i += 1;
                    let e = *self.b.get(self.i).ok_or_else(|| self.hata("kaçış yarım"))?;
                    self.i += 1;
                    match e {
                        b'"' => cikti.push('"'),
                        b'\\' => cikti.push('\\'),
                        b'/' => cikti.push('/'),
                        b'b' => cikti.push('\u{8}'),
                        b'f' => cikti.push('\u{c}'),
                        b'n' => cikti.push('\n'),
                        b'r' => cikti.push('\r'),
                        b't' => cikti.push('\t'),
                        b'u' => {
                            let u = self.hex4()?;
                            cikti.push(self.kod_noktasi(u)?);
                        }
                        _ => return Err(self.hata("geçersiz kaçış")),
                    }
                }
                Some(_) => return Err(self.hata("dizede denetim karakteri")),
            }
        }
    }

    /// \uXXXX değerini char yapar; vekil çiftleri birleştirir, yetim vekil -> U+FFFD.
    fn kod_noktasi(&mut self, u: u32) -> Result<char, String> {
        if (0xD800..0xDC00).contains(&u) {
            // Yüksek vekil: ardından \uDC00..DFFF gelmeli
            if self.b[self.i..].starts_with(b"\\u") {
                let kayit = self.i;
                self.i += 2;
                let alt = self.hex4()?;
                if (0xDC00..0xE000).contains(&alt) {
                    let c = 0x10000 + ((u - 0xD800) << 10) + (alt - 0xDC00);
                    return Ok(char::from_u32(c).unwrap_or('\u{FFFD}'));
                }
                self.i = kayit; // ikinci kaçışı tüketme
            }
            return Ok('\u{FFFD}');
        }
        Ok(char::from_u32(u).unwrap_or('\u{FFFD}'))
    }

    fn dizi(&mut self, derinlik: usize) -> Result<Json, String> {
        self.i += 1;
        let mut v = Vec::new();
        self.bosluk();
        if self.b.get(self.i) == Some(&b']') {
            self.i += 1;
            return Ok(Json::Arr(v));
        }
        loop {
            v.push(self.deger(derinlik + 1)?);
            self.bosluk();
            match self.b.get(self.i) {
                Some(b',') => self.i += 1,
                Some(b']') => {
                    self.i += 1;
                    return Ok(Json::Arr(v));
                }
                _ => return Err(self.hata("',' ya da ']' bekleniyordu")),
            }
        }
    }

    fn nesne(&mut self, derinlik: usize) -> Result<Json, String> {
        self.i += 1;
        let mut v = Vec::new();
        self.bosluk();
        if self.b.get(self.i) == Some(&b'}') {
            self.i += 1;
            return Ok(Json::Obj(v));
        }
        loop {
            self.bosluk();
            if self.b.get(self.i) != Some(&b'"') {
                return Err(self.hata("anahtar bekleniyordu"));
            }
            let k = self.metin()?;
            self.bosluk();
            if self.b.get(self.i) != Some(&b':') {
                return Err(self.hata("':' bekleniyordu"));
            }
            self.i += 1;
            let d = self.deger(derinlik + 1)?;
            v.push((k, d));
            self.bosluk();
            match self.b.get(self.i) {
                Some(b',') => self.i += 1,
                Some(b'}') => {
                    self.i += 1;
                    return Ok(Json::Obj(v));
                }
                _ => return Err(self.hata("',' ya da '}' bekleniyordu")),
            }
        }
    }
}

#[cfg(test)]
mod testler {
    use super::*;

    #[test]
    fn kacislar() {
        let d = ayristir(r#""a\"b\\c\/d\n\t\r\b\f \u00e7\u0131""#).unwrap();
        assert_eq!(d.metin().unwrap(), "a\"b\\c/d\n\t\r\u{8}\u{c} çı");
    }

    #[test]
    fn vekil_cift() {
        let d = ayristir(r#""x\ud83d\ude00y""#).unwrap();
        assert_eq!(d.metin().unwrap(), "x😀y");
        // yetim vekiller
        assert_eq!(ayristir(r#""\ud83d""#).unwrap().metin().unwrap(), "\u{FFFD}");
        assert_eq!(ayristir(r#""\ude00""#).unwrap().metin().unwrap(), "\u{FFFD}");
        // yüksek vekil + başka kaçış: ikincisi korunur
        assert_eq!(ayristir(r#""\ud83d\u0041""#).unwrap().metin().unwrap(), "\u{FFFD}A");
    }

    #[test]
    fn ic_ice() {
        let d = ayristir(
            r#" {"a": [1, 2.5, -3e2, {"b": null, "c": true}], "d": {"e": {"f": "g"}}, "h": false, "bos": [], "bn": {}} "#,
        )
        .unwrap();
        let a = d.al("a").unwrap().dizi().unwrap();
        assert_eq!(a.len(), 4);
        assert_eq!(a[0].sayi(), Some(1.0));
        assert_eq!(a[1].sayi(), Some(2.5));
        assert_eq!(a[2].sayi(), Some(-300.0));
        assert_eq!(a[3].al("b"), Some(&Json::Null));
        assert_eq!(a[3].al("c"), Some(&Json::Bool(true)));
        assert_eq!(d.al("d").unwrap().al("e").unwrap().al("f").unwrap().metin(), Some("g"));
        assert_eq!(d.al("h"), Some(&Json::Bool(false)));
        assert_eq!(d.al("bos").unwrap().dizi().unwrap().len(), 0);
    }

    #[test]
    fn gecersizler() {
        for s in [
            "", "{", "[1,", r#"{"a" 1}"#, r#""abc"#, "tru", "01x", "[1 2]", r#""\x""#, r#""\u12""#, "1 2", "-", "1.",
            "\"a\nb\"",
        ] {
            assert!(ayristir(s).is_err(), "hata bekleniyordu: {s:?}");
        }
        // aşırı derinlik panik değil Err
        let derin = "[".repeat(10_000);
        assert!(ayristir(&derin).is_err());
    }

    #[test]
    fn utf8_korunur() {
        let d = ayristir("\"şğüİ çö 日本\"").unwrap();
        assert_eq!(d.metin().unwrap(), "şğüİ çö 日本");
    }
}
