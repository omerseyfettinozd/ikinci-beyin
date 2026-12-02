//! Dış komutlar: zaman aşımlı çalıştırma soyutlaması (testte taklit edilir).

use std::io::Read;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

/// Her dış komut için en çok bu kadar beklenir (ms).
pub const ZAMAN_ASIMI_MS: u64 = 400;

pub trait Dis: Sync {
    /// Komutu çalıştırır; başarılı çıkışta stdout baytlarını döner.
    /// Zaman aşımı, bulunamama ya da sıfır dışı çıkış -> None.
    fn calistir(&self, program: &str, args: &[&str]) -> Option<Vec<u8>>;
}

pub struct Gercek;

impl Dis for Gercek {
    fn calistir(&self, program: &str, args: &[&str]) -> Option<Vec<u8>> {
        let mut cocuk = Command::new(program)
            .args(args)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        let mut cikis = cocuk.stdout.take()?;
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let mut v = Vec::new();
            let _ = cikis.read_to_end(&mut v);
            let _ = tx.send(v);
        });
        let son = Instant::now() + Duration::from_millis(ZAMAN_ASIMI_MS);
        loop {
            match cocuk.try_wait() {
                Ok(Some(durum)) => {
                    if !durum.success() {
                        return None;
                    }
                    let kalan = son.saturating_duration_since(Instant::now());
                    return rx.recv_timeout(kalan.max(Duration::from_millis(50))).ok();
                }
                Ok(None) => {
                    if Instant::now() >= son {
                        let _ = cocuk.kill();
                        let _ = cocuk.wait();
                        return None;
                    }
                    thread::sleep(Duration::from_millis(2));
                }
                Err(_) => return None,
            }
        }
    }
}

#[cfg(test)]
mod testler {
    use super::*;

    #[test]
    fn cikti_alinir() {
        let c = Gercek.calistir("echo", &["merhaba"]).unwrap();
        assert_eq!(c, b"merhaba\n");
    }

    #[test]
    fn zaman_asimi_ve_hatalar() {
        let t = Instant::now();
        assert!(Gercek.calistir("sleep", &["5"]).is_none());
        assert!(t.elapsed() < Duration::from_millis(1500));
        assert!(Gercek.calistir("false", &[]).is_none());
        assert!(Gercek.calistir("yok-boyle-komut-xyz", &[]).is_none());
    }
}
