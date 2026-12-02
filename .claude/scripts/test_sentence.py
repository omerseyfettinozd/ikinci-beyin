import unittest

import _sentence
import score
from _sentence import (
    balanced, balanced_prefix_length, clean_sentence_boundary, has_sentence_end,
    is_decimal_point, is_record_text, sentence_cut, MIN_SENTENCE_CHARS,
)


class TestSentenceHelpers(unittest.TestCase):
    def test_balanced(self):
        self.assertTrue(balanced("bir karar (kesin) alindi."))
        self.assertFalse(balanced("bir karar (kesin alindi."))
        self.assertTrue(balanced("liste [1] ve [2]"))

    def test_balanced_prefix_length(self):
        self.assertEqual(balanced_prefix_length("abc"), 3)
        self.assertEqual(balanced_prefix_length("ab(cd"), 2)
        self.assertEqual(balanced_prefix_length("ab(cd)ef"), 8)
        self.assertEqual(balanced_prefix_length("ab)cd"), 2)

    def test_is_decimal_point(self):
        self.assertTrue(is_decimal_point("surum 5.5 kuruldu", 7))
        self.assertFalse(is_decimal_point("adim 1. bitti", 5))
        self.assertFalse(is_decimal_point(".basi", 0))

    def test_sentence_cut_needs_minimum(self):
        self.assertEqual(sentence_cut("Tamam. " + "b" * 300, 180), -1)
        self.assertEqual(MIN_SENTENCE_CHARS, 40)

    def test_sentence_cut_rejects_unbalanced(self):
        text = "Onceki paragrafta (acik parantez vardi. Sonrasi uzun metin. " + "c" * 200
        self.assertEqual(sentence_cut(text, 180), -1)


class TestSentenceBoundaryContract(unittest.TestCase):
    def test_short_text_untouched(self):
        self.assertEqual(clean_sentence_boundary("Kisa bir karar.", 180), "Kisa bir karar.")

    def test_never_cuts_mid_word(self):
        text = ("İkinci Beyin otomasyon sistemine 3, 4 ve 5 numaralı yetenekleri "
                "kazandırmak için hazırladığım kapsamlı uygulama planı hazırlandı: "
                "👉 [İkinci Beyin Otomasyon Geliştirme Planı (implementation plan)")
        out = clean_sentence_boundary(text, 180)
        self.assertTrue(out.endswith("..."))
        self.assertNotIn("(implem", out)
        self.assertTrue(balanced(out))

    def test_no_boundary_returns_empty(self):
        self.assertEqual(clean_sentence_boundary("z" * 300, 180), "")

    def test_budget_never_exceeded(self):
        for text in ("x " * 200, "a" * 400, "Test. " + "b" * 400):
            for budget in (140, 180, 200, 500):
                out = clean_sentence_boundary(text, budget)
                self.assertLessEqual(len(out), budget, f"{budget} bütçe aşıldı")

    def test_output_always_passes_read_gate(self):
        """Yazan tarafin ciktisi okan tarafin kapisindan gecmeli.

        Sozlesmenin asil garantisi budur: iki kapi ayrilirsa yazan taraf
        gecerli uretir, okan taraf reddeder ve sistem sessizce bos kalir.
        """
        samples = [
            "İkinci Beyin otomasyon sistemine 3, 4 ve 5 numaralı yetenekleri "
            "kazandırmak için hazırladığım kapsamlı uygulama planı hazırlandı: "
            "👉 [İkinci Beyin Otomasyon Geliştirme Planı (implementation plan)",
            "Motor uyarisi: C++ Motoru (engine/src/core/thing.cpp) icinde sorun var. " + "y" * 200,
            "Surum 5.5 ile kurulum yapildi ve butun testler gecti. " + "b" * 300,
            "Faz 5 gecis karari degistirildi. " + "gerekce ayrica yazildi. " + "x" * 300,
            "word " * 60,
            "z" * 300,
            "Kisa bir karar.",
        ]
        for text in samples:
            for budget in (140, 180, 200, 500):
                out = clean_sentence_boundary(text, budget)
                if out:
                    self.assertTrue(
                        is_record_text(out),
                        f"bütçe {budget}: çıktı okan kapısını geçemedi -> {out[-50:]!r}")


class TestRecordTextGate(unittest.TestCase):
    """Kisa etiket gecer, uzun yarim-kalem gecmez.

    Bu ayrim kirpma kalintisini ayiklar: butce 140 karakterden basladigi icin
    kisa bir madde kirpma artigi olamaz.
    """

    LABELS = [
        "Taslagi",
        "C++20 Motor & Render Cekirdegi",
        "Onaylandi",
        "Iki nokta: sarti net",
    ]

    def test_short_labels_are_records(self):
        for text in self.LABELS:
            self.assertTrue(is_record_text(text), f"etiket elendi: {text!r}")

    def test_long_truncation_fragments_are_not_records(self):
        fragments = [
            "Onemli Konusma: ekran goruntusu ve test sonuclari paylasildi, ardindan "
            "planlama yapildi ve butun maddeler tek tek ele alindi, sonrasi",
            "Mevcut aşamada 1. Aşama (Sistemi Sağlamlaştırma) adımlarının büyük "
            "kısmı (Standalone Player, SDL3 Donanım Sesi, Editör Panel Ayrıştırması) "
            "tamamlandı ve sıra",
        ]
        for text in fragments:
            self.assertFalse(is_record_text(text), f"kirpma kalintisi gecti: {text!r}")

    def test_short_fragment_stays_a_label(self):
        # Esik bilincli: kisa madde kirpma artigi olamaz, etiket sayilir.
        self.assertTrue(is_record_text("metni yapistir. Bund"))

    def test_long_complete_sentence_is_record(self):
        text = ("Faz 5 gecis karari degistirildi ve bunun gerekcesi ayrica "
                "yol haritasina islendi.")
        self.assertGreaterEqual(len(text.strip()), MIN_SENTENCE_CHARS)
        self.assertTrue(is_record_text(text))

    def test_empty_is_not_record(self):
        self.assertFalse(is_record_text(""))
        self.assertFalse(is_record_text("    "))


class TestFlushDelegation(unittest.TestCase):
    """flush'in sarmalayicisi kuralin tek sahibiyle ayni sonucu vermeli.

    `_redact` icin de ayni desen kurulmus ve parite tablosuyla kilitlenmisti:
    iki kopya birbirinden ayrilirsa iki taraf farkli kayit uretir.
    """

    SAMPLES = [
        "Kisa bir karar.",
        "Taslagi",
        "İkinci Beyin otomasyon sistemine 3, 4 ve 5 numaralı yetenekleri "
        "kazandırmak için hazırladığım kapsamlı uygulama planı hazırlandı: "
        "👉 [İkinci Beyin Otomasyon Geliştirme Planı (implementation plan)",
        "Motor uyarisi: C++ Motoru (engine/src/core/thing.cpp) icinde sorun var. " + "y" * 200,
        "Surum 5.5 ile kurulum yapildi ve butun testler gecti. " + "b" * 300,
        "z" * 300,
        "word " * 60,
    ]

    def test_wrapper_matches_shared_rule(self):
        import flush
        for text in self.SAMPLES:
            for budget in (140, 180, 200, 500):
                self.assertEqual(
                    flush._clean_sentence_boundary(text, budget),
                    clean_sentence_boundary(text, budget),
                    f"bütçe {budget}: sarmalayıcı kuraldan saptı")

    def test_wrapper_enforces_read_gate(self):
        import flush
        for text in self.SAMPLES:
            out = flush._clean_sentence_boundary(text, 180)
            if out:
                self.assertTrue(is_record_text(out), f"okan kapısını geçemedi: {out[-40:]!r}")


class TestGateParity(unittest.TestCase):
    """`has_sentence_end` ile `score.is_intact` ayni metni ayni hikmeyi anlatmali.

    Tek fark kasitli: `...` ile isaretlenmis kirpma. Kirpma butun bir cumledir,
    bu yuzden okan kapisindan gcer; yalnizca sozdizimsel dengeyi olcer.
    """

    CASES = [
        "",
        "   ",
        "Kisa bir karar.",
        "Soru mu?",
        "Hallet!",
        "Ad —",
        "**Baslik:**",
        "Bir sey yapildi (ama yarim",
        "Bir sey yapildi) ve bitti.",
        "Liste [1] kaldi",
        "Liste [1] kaldi.",
        'Soz "acik kaldi',
        'Soz "kapandi" oldu.',
        "Metin... kesildi",
        "Metin nokta ile bitti",
        "Satir sonu tirnak `",
    ]

    def test_parity_with_is_intact(self):
        for text in self.CASES:
            if text.strip().endswith("..."):
                continue
            self.assertEqual(
                has_sentence_end(text), score.is_intact(text),
                f"kapilar ayristi: {text!r}")

    def test_ellipsis_is_accepted_by_both_paths(self):
        self.assertTrue(has_sentence_end("Metin kesildi..."))
        self.assertTrue(score.is_intact("Metin kesildi..."))


if __name__ == '__main__':
    unittest.main()
