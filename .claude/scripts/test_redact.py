"""Parity checks for the shared _redact helper (ertelenen birlestirme)."""
import unittest

import _redact
import flush
import memory_maintain as memory


SAMPLES = [
    "Kullanici promptu <USER_REQUEST> test </USER_REQUEST>",
    "Oturum <ADDITIONAL_METADATA> time is: 2026-09-08 </ADDITIONAL_METADATA> son",
    "Kirik kuyruk <ADDITIONAL_METADATA> time <",
    "Token ghp_1234567890abcdefghijklmnopqrstuvwxyz burada",
    "Anahtar sk-ant-abcdefghij1234567890 gizli",
    "Duz metin `kod` isareti ve   bosluklar",
    "<think>gizli dusunce</think> acik metin",
    "Webhook https://discord.com/api/webhooks/123/abcDEF_ghi son",
    "Normal URL https://ornek.com/sayfa bozulmamali",
    "Yarim kalan etiket <subagent_reminder",
]


class RedactTests(unittest.TestCase):
    def test_flush_delegates_to_shared(self):
        for sample in SAMPLES:
            with self.subTest(sample=sample):
                self.assertEqual(flush.strip_tag_noise(sample), _redact.strip_tag_noise(sample))

    def test_maintain_delegates_to_shared(self):
        for sample in SAMPLES:
            with self.subTest(sample=sample):
                self.assertEqual(memory.clean(sample), _redact.clean(sample))

    def test_wrapper_behavior_preserved(self):
        self.assertEqual(flush.strip_tag_noise(None), "")
        self.assertEqual(flush.strip_tag_noise(123), "")
        self.assertIn("kod", memory.clean("`kod`"))
        self.assertNotIn("`", memory.clean("`kod`"))
        self.assertIn("`kod`", flush.strip_tag_noise("`kod`"))
        self.assertEqual(memory.clean("cok   fazla\nbosluk"), "cok fazla bosluk")
        self.assertNotIn("ghp_", flush.strip_tag_noise("x ghp_1234567890abcdefghijklmnopqrstuvwxyz"))
        self.assertNotIn("ghp_", memory.clean("x ghp_1234567890abcdefghijklmnopqrstuvwxyz"))
        self.assertIn("https://ornek.com/sayfa", flush.strip_tag_noise("bak https://ornek.com/sayfa"))
        self.assertIn("https://ornek.com/sayfa", memory.clean("bak https://ornek.com/sayfa"))




class FastPathTests(unittest.TestCase):
    """On-eleme ciktiyi degistirmemeli.

    Hizli yol yalnizca "hicbir tetikleyici yok" derse devreye giriyor.
    Yanlislikla bir etiketi veya sirreyi atlamak sessiz veri kaybi olurdu;
    bu yuzden her tetikleyici sinifinin bir karsiligi test edilir.
    """

    TRIGGERED = [
        "<!-- yorum --> kalan",
        "<think>gizli</think>gorunen",
        "<ADDITIONAL_METADATA> x </ADDITIONAL_METADATA> son",
        "</ADDITIONAL_METADATA> son",
        "<USER_REQUEST> istek </USER_REQUEST>",
        "</USER_REQUEST> son",
        "<original_task> eski</original_task>",
        "</original_task> son",
        "<user_information> bilgi</user_information>",
        "<user_rules> kural</user_rules>",
        "<instructions> emir</instructions>",
        "<prior_attempt> onceki</prior_attempt>",
        "<Identity> kimlik</Identity>",
        "</Identity> son",
        "<subagent_reminder> hatirlatma</subagent_reminder>",
        "</subagent_reminder> son",
        "<user_context> baglam</user_context>",
        "</user_context> son",
        "<user_assistant> yanit</user_assistant>",
        "</user_assistant> son",
        "token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345",
        "token github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345",
        "token sk-ant-0123456789abcdefghij",
        "token sk-0123456789abcdefghijklmnop",
        "token AIza" + "A" * 35,
        "key AKIAABCDEFGHIJKLMNOP",
        "https://discord.com/api/webhooks/123/abcDEF123",
        "https://hooks.slack.com/services/T000/B000/XXXX",
        "-----BEGIN PRIVATE KEY-----",
        "-----BEGIN RSA PRIVATE KEY-----",
        "LLM_ABCDEFGHIJKL",
        "metin sonunda </USER_RE",
    ]

    # Hicbir tetikleyiciyi icermeyen metinler: hizli yoldan gecer.
    CLEAN = [
        "duz metin, hicbir etiket yok",
        "yol: 300-Projects/Rowl-Engine.md",
        "turkce karakterler: ığşçöü",
        "",
    ]

    # Tetikleyici icerir ama **zincir donusumu degistirmez**; on-eleme
    # temkinlidir ve bunlari yine de zincire sokar. `sk-` ("disk-") ve `<`
    # (karsilastirma) bu yuzden yanlis pozitiftir.
    CONSERVATIVE = [
        "karsilastirma: a < b ve c > d",
        "disk-uyumlu surum",
        "API anahtarin degeri <REDACTED>",
    ]

    def test_every_trigger_class_is_still_redacted(self):
        for text in self.TRIGGERED:
            self.assertNotEqual(_redact.strip_tag_noise(text), text,
                                 f"tetikleyici atlandi: {text!r}")

    def test_clean_text_is_untouched(self):
        for text in self.CLEAN:
            self.assertEqual(_redact.strip_tag_noise(text), text.strip(),
                             f"temiz metin bozuldu: {text!r}")

    def test_wrapper_tags_are_stripped(self):
        """Ajan sarmalayici etiketleri bellege sizmamali.

        Zincir onceye kadar `</?context>` yakaliyordu ama `<user_context>` ve
        `<user_assistant>`yi yakalamiyordu; bu etiketler hafiza notlarina
        dogrudan siziyordu.
        """
        for tag in ("user_context", "user_assistant", "context"):
            text = f"<{tag}> gizli</{tag}> gorunen"
            self.assertEqual(_redact.strip_tag_noise(text), "gizli gorunen", tag)

    def test_clean_text_skips_the_regex_chain(self):
        """Hizli yol gercekten devrede mi?

        Kimlik denetimi ise yaramaz: CPython'un `re.sub` uygulama yoksa
        girdi nesnesini **ayni** dondurur. Bu yuzden cagri sayilir.
        On-eleme silinirse bu test duser; boylece hizlilik kaybi sessizce
        fark edilmez.
        """
        import re as _re
        for text in self.CLEAN:
            calls = []
            original = _re.sub
            _re.sub = lambda *a, **k: (calls.append(a), original(*a, **k))[1]
            try:
                _redact._core(text)
            finally:
                _re.sub = original
            self.assertEqual(calls, [],
                             f"temiz metin regex zincirine girdi: {text!r}")

    def test_conservative_triggers_still_enter_the_chain(self):
        """Tetikleyici var ama cikti degismez — on-eleme temkinli.

        `sk-` ("disk-") ve `<` (karsilastirma) yanlis pozitiftir. Yanlis
        pozitif yalnizca hiz kaybi demektir; yanlis negatif ise etiketi
        bellege birakirdi. Yon bu yuzden bilincli.
        """
        import re as _re
        for text in self.CONSERVATIVE:
            calls = []
            original = _re.sub
            _re.sub = lambda *a, **k: (calls.append(a), original(*a, **k))[1]
            try:
                result = _redact.strip_tag_noise(text)
            finally:
                _re.sub = original
            self.assertTrue(calls, f"beklenmedik: zincire girmemeliydi: {text!r}")
            self.assertEqual(result, text.strip())

    def test_dirty_text_does_enter_the_chain(self):
        import re as _re
        for text in self.TRIGGERED:
            calls = []
            original = _re.sub
            _re.sub = lambda *a, **k: (calls.append(a), original(*a, **k))[1]
            try:
                _redact._core(text)
            finally:
                _re.sub = original
            self.assertTrue(calls, f"kirli metin hizli yoldan gecti: {text!r}")

    def test_fast_path_matches_full_chain(self):
        """On-eleme sonucu degistirmemeli: tam zincirle karsilastir."""
        import re as _re

        def full_chain(value):
            value = _re.sub(r"<!--.*?-->", "", value, flags=_re.DOTALL)
            value = _re.sub(r"<(?:think|thought|antml:thinking)>.*?(?:</(?:think|thought|antml:thinking)>|$)",
                            "", value, flags=_re.DOTALL | _re.IGNORECASE)
            value = _re.sub(r"<ADDITIONAL_METADATA>.*?(?:</ADDITIONAL_METADATA>|</?ADDITI[^>]*>|/?>|$)",
                            "", value, flags=_re.DOTALL | _re.IGNORECASE)
            value = _re.sub(r"</?ADDITI[^>]*>", "", value, flags=_re.IGNORECASE)
            for tag in ("USER_REQUEST", "original_task", "user_information",
                        "user_rules", "user_context", "context", "instructions",
                        "user_assistant", "prior_attempt", "Identity",
                        "subagent_reminder"):
                value = _re.sub(r"</?%s>" % tag, "", value, flags=_re.IGNORECASE)
            for pat, rep in (
                (r"ghp_[A-Za-z0-9_]{20,}", "[REDACTED_TOKEN]"),
                (r"github_pat_[A-Za-z0-9_]{20,}", "[REDACTED_TOKEN]"),
                (r"sk-ant-[A-Za-z0-9_-]{10,}", "[REDACTED_TOKEN]"),
                (r"sk-[A-Za-z0-9_-]{20,}", "[REDACTED_TOKEN]"),
                (r"AIza[0-9A-Za-z_-]{35}", "[REDACTED_TOKEN]"),
                (r"AKIA[0-9A-Z]{16}", "[REDACTED_TOKEN]"),
                (r"https?://discord\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]+", "[REDACTED_WEBHOOK]"),
                (r"https?://hooks\.slack\.com/services/[A-Za-z0-9/]+", "[REDACTED_WEBHOOK]"),
                (r"-----BEGIN (?:RSA |OPENSSH |EC |DSA |PGP )?PRIVATE KEY-----", "[REDACTED_PRIVATE_KEY]"),
                (r"LLM_[A-Za-z0-9_-]{10,}", "[REDACTED_MUSE_KEY]"),
            ):
                value = _re.sub(pat, rep, value)
            return _re.sub(r"\s*</?[A-Za-z0-9_]*$", "", value)

        samples = self.TRIGGERED + self.CLEAN + self.CONSERVATIVE
        for text in samples:
            self.assertEqual(_redact._core(text), full_chain(text),
                             f"on-eleme sonucu degistirdi: {text!r}")

if __name__ == "__main__":
    unittest.main()
