//! LZ4 blok açıcı ve Firefox mozlz4 sarmalayıcısı (yalnız std).
//! Bozuk girdide panik yok, `Err` döner.

/// Açılmış boyut üst sınırı (bozuk başlıkla dev bellek ayrılmasın).
const BOYUT_SINIRI: usize = 512 * 1024 * 1024;

const SIHIR: &[u8; 8] = b"mozLz40\0";

/// Firefox mozlz4: 8 bayt sihir + 4 bayt LE açılmış boyut + LZ4 blok.
pub fn mozlz4_ac(veri: &[u8]) -> Result<Vec<u8>, String> {
    if veri.len() < 12 || &veri[..8] != SIHIR {
        return Err("mozlz4 sihri yok".into());
    }
    let boyut = u32::from_le_bytes([veri[8], veri[9], veri[10], veri[11]]) as usize;
    blok_ac(&veri[12..], boyut)
}

/// LZ4 BLOCK verisini açar; çıktı tam `beklenen` bayt olmalı.
pub fn blok_ac(girdi: &[u8], beklenen: usize) -> Result<Vec<u8>, String> {
    if beklenen > BOYUT_SINIRI {
        return Err("açılmış boyut çok büyük".into());
    }
    let mut cikti: Vec<u8> = Vec::with_capacity(beklenen);
    let mut i = 0usize;
    while i < girdi.len() {
        let token = girdi[i];
        i += 1;

        // Literal uzunluğu
        let mut lit = (token >> 4) as usize;
        if lit == 15 {
            loop {
                let b = *girdi.get(i).ok_or("literal uzunluğu yarım")?;
                i += 1;
                lit = lit.checked_add(b as usize).ok_or("uzunluk taştı")?;
                if b != 255 {
                    break;
                }
            }
        }
        let son = i.checked_add(lit).ok_or("uzunluk taştı")?;
        if son > girdi.len() {
            return Err("literal girdiyi aşıyor".into());
        }
        if cikti.len() + lit > beklenen {
            return Err("çıktı beklenenden büyük".into());
        }
        cikti.extend_from_slice(&girdi[i..son]);
        i = son;

        // Son dizi yalnız literaldir
        if i == girdi.len() {
            break;
        }

        // Eşleşme: 2 bayt LE ofset
        if i + 2 > girdi.len() {
            return Err("ofset yarım".into());
        }
        let ofset = u16::from_le_bytes([girdi[i], girdi[i + 1]]) as usize;
        i += 2;
        if ofset == 0 || ofset > cikti.len() {
            return Err("geçersiz ofset".into());
        }
        let mut eslesme = (token & 15) as usize;
        if eslesme == 15 {
            loop {
                let b = *girdi.get(i).ok_or("eşleşme uzunluğu yarım")?;
                i += 1;
                eslesme = eslesme.checked_add(b as usize).ok_or("uzunluk taştı")?;
                if b != 255 {
                    break;
                }
            }
        }
        eslesme = eslesme.checked_add(4).ok_or("uzunluk taştı")?; // minmatch = 4
        if cikti.len() + eslesme > beklenen {
            return Err("çıktı beklenenden büyük".into());
        }
        kopyala(&mut cikti, ofset, eslesme);
    }
    if cikti.len() != beklenen {
        return Err(format!("boyut uyuşmuyor: {} != {}", cikti.len(), beklenen));
    }
    Ok(cikti)
}

/// Çıktının sonundan `ofset` geriden `n` bayt kopyalar (örtüşebilir).
fn kopyala(cikti: &mut Vec<u8>, ofset: usize, n: usize) {
    let baslangic = cikti.len() - ofset;
    if ofset >= n {
        cikti.extend_from_within(baslangic..baslangic + n);
    } else {
        // Örtüşen kopya: bayt bayt (RLE benzeri)
        for k in 0..n {
            let b = cikti[baslangic + k];
            cikti.push(b);
        }
    }
}

#[cfg(test)]
mod testler {
    use super::*;

    #[test]
    fn bilinen_blok_eslesmeli() {
        // "abcd" + eşleşme(ofset 4, uzunluk 8) + "xy"
        let blok = [0x44, b'a', b'b', b'c', b'd', 0x04, 0x00, 0x20, b'x', b'y'];
        let c = blok_ac(&blok, 14).unwrap();
        assert_eq!(c, b"abcdabcdabcdxy");
    }

    #[test]
    fn ortusen_kopya() {
        // "a" + eşleşme(ofset 1, uzunluk 10) + boş son dizi
        let blok = [0x16, b'a', 0x01, 0x00, 0x00];
        let c = blok_ac(&blok, 11).unwrap();
        assert_eq!(c, b"aaaaaaaaaaa");
        // ofset 2 örtüşme: "ab" + 7 bayt -> "ababababa"
        let blok = [0x23, b'a', b'b', 0x02, 0x00, 0x00];
        assert_eq!(blok_ac(&blok, 9).unwrap(), b"ababababa");
    }

    #[test]
    fn uzatilmis_uzunluklar() {
        // 20 literal (15 + 5) ve eşleşme uzunluğu 15 + 255 + 3 + 4
        let mut blok = vec![0xFF, 0x05];
        blok.extend_from_slice(&[b'z'; 20]);
        blok.extend_from_slice(&[0x01, 0x00]); // ofset 1
        blok.extend_from_slice(&[255, 3]); // 15 + 255 + 3 = 273, +4 = 277
        blok.push(0x00); // boş son dizi
        let c = blok_ac(&blok, 20 + 277).unwrap();
        assert_eq!(c.len(), 297);
        assert!(c.iter().all(|&b| b == b'z'));
    }

    #[test]
    fn bozuk_girdi_err() {
        // literal girdiyi aşıyor
        assert!(blok_ac(&[0x50, b'a'], 5).is_err());
        // ofset sıfır
        assert!(blok_ac(&[0x10, b'a', 0x00, 0x00, 0x00], 5).is_err());
        // ofset çıktıdan büyük
        assert!(blok_ac(&[0x10, b'a', 0x05, 0x00, 0x00], 5).is_err());
        // ofset yarım
        assert!(blok_ac(&[0x10, b'a', 0x01], 5).is_err());
        // boyut uyuşmuyor
        assert!(blok_ac(&[0x20, b'a', b'b'], 5).is_err());
        // beklenenden büyük
        assert!(blok_ac(&[0x30, b'a', b'b', b'c'], 2).is_err());
        // uzunluk uzantısı yarım
        assert!(blok_ac(&[0xF0], 5).is_err());
        // devasa boyut talebi
        assert!(blok_ac(&[0x00], usize::MAX).is_err());
        // rastgele çöp panik etmemeli
        for s in 0..2000u32 {
            let mut x = s.wrapping_mul(2654435761);
            let mut v = Vec::new();
            for _ in 0..(s % 40) {
                x = x.wrapping_mul(1664525).wrapping_add(1013904223);
                v.push((x >> 24) as u8);
            }
            let _ = blok_ac(&v, (s % 64) as usize);
        }
    }

    #[test]
    fn mozlz4_sarmali() {
        let blok = [0x44, b'a', b'b', b'c', b'd', 0x04, 0x00, 0x20, b'x', b'y'];
        let mut d = Vec::new();
        d.extend_from_slice(b"mozLz40\0");
        d.extend_from_slice(&14u32.to_le_bytes());
        d.extend_from_slice(&blok);
        assert_eq!(mozlz4_ac(&d).unwrap(), b"abcdabcdabcdxy");
        d[0] = b'X';
        assert!(mozlz4_ac(&d).is_err());
        assert!(mozlz4_ac(b"mozLz40\0").is_err());
    }
}
