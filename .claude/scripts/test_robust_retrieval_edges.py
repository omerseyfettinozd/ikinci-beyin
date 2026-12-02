"""Retrieval/ranking/excerpt zincirinin kirilgan uclari icin sentetik regresyon kilitleri.

Tamamen sentetik fixture'lar; gercek gorev verisi, gold metni, gorev ID'si,
canli kasa veya benchmark/holdout alani kullanilmaz. Dosya sistemi, ag ve
gecici dizin kullanilmaz; her sey bellek icidir.

Kapsam:
  (a) devasa tek-paragraf notta capali cumlenin korunmasi (window)
  (b) ondalik nokta / URL iceren metinde cumle kesimi (5.5 korunur;
      URL, cumle-butunlugunu koruyan katmanda bolunmez)
  (c) 10+ ozdes kopya + 2 distinct havuzda cesitlilik rezervi (note_rank)
  (d) bos / tek-karakter / yalnizca-noktalama girdilerinde cokmesizlik
  (e) butce sinirlarinda (300/600/3000) tasma yoklugu

Bilinen ve BURADA KILITLENMEYEN kiriklar (kod degistirilmedi, yalnizca rapor):
  * `_sentence.sentence_cut`, URL icindeki noktayi cumle sonu sayar
    (or. budget 120'de "example.com" icinde keser); whitespace sarti yok,
    yalnizca ondalik nokta elenir.
  * `evidence_window.window`, butce 300 iken kesimi `sentence_cut`'tan
    aldigi durumda pencereyi URL ortasinda bitirebilir.
  * `evidence_window._rewind_to_sentence_start`, konumu URL icindeki bir
    noktanin hemen sonuna denk gelen girdide (or. "ornek-sunucu.example"
    icindeki nokta sonrasi) URL ortasini "temiz kenar" sayar; cunku
    `_is_sentence_start` sonlandiricidan sonra bosluk sarti aramaz
    (ornek: pos 49 -> 49 doner, cumle basi 24'e sarilmaz).
  * 600 karakterlik excerpt pasajindan kucuk butcede (300) devasa
    tek-paragraf notta capali cumlenin yalnizca basi gorunur; tam cumle
    garantisi yoktur (tasarim siniri olarak gozlemlendi).
"""

import unittest

import _sentence as rule
import evidence_window as ew
import memory_search as ms
import note_rank as nr
from evidence_window import window, windows


def _mid_word_cut(body: str, offset: int) -> bool:
    if offset <= 0 or offset >= len(body):
        return False
    return body[offset - 1].isalnum() and body[offset].isalnum()


PAD = "Arsiv kaydi icin dolgu cumlesi burada duruyor ve sayim suruyor. "
ANCHOR = ("Zebra kivi mango olcu degeri 5.5 olarak kaydedildi "
          "ve sistem kararli calisti.")
QUERY = "zebra kivi mango olcu degeri kaydedildi"


def _huge_single_paragraph() -> str:
    # Tek paragraf (paragraf arasi bos satir yok), ~15KB.
    return "# Baslik\n\n" + PAD * 120 + ANCHOR + " " + PAD * 120 + "\n"


class HugeSingleParagraphAnchorTests(unittest.TestCase):
    """(a) Devasa tek-paragraf notta capali cumle korunur."""

    def test_anchor_preserved_at_600_and_3000(self):
        body = _huge_single_paragraph()
        self.assertGreater(len(body), 3000)
        for budget in (600, 3000):
            result = window(body, QUERY, max_chars=budget)
            self.assertIn(ANCHOR, result["text"],
                          f"butce {budget}: capali cumle dustu")
            self.assertLessEqual(len(result["text"]), budget)
            self.assertEqual(result["text"],
                             body[result["start_offset"]:result["end_offset"]])
            self.assertTrue(result["context_omitted"])

    def test_tiny_budget_keeps_bounds_without_mid_word_cut(self):
        # 300'luk butce tam cumleyi sigdiramayabilir; ama butce, ofset
        # butunlugu ve kelime-butunlugu bozulmamalidir.
        body = _huge_single_paragraph()
        result = window(body, QUERY, max_chars=300)
        self.assertLessEqual(len(result["text"]), 300)
        self.assertEqual(result["text"],
                         body[result["start_offset"]:result["end_offset"]])
        self.assertFalse(_mid_word_cut(body, result["end_offset"]))
        self.assertTrue(result["context_omitted"])

    def test_windows_total_never_exceeds_budget_on_huge_paragraph(self):
        body = _huge_single_paragraph()
        for budget in (300, 600, 3000):
            result = windows(body, QUERY, max_chars=budget)
            total = (len(result["primary"]["text"])
                     + sum(len(item["text"]) for item in result["additional"]))
            self.assertLessEqual(total, budget)
            self.assertEqual(total, result["exposed_source_chars"])


class DecimalAndUrlSentenceTests(unittest.TestCase):
    """(b) Ondalik nokta / URL iceren metinde cumle kesimi."""

    def test_decimal_point_is_not_a_sentence_end(self):
        text = "Olcu 5.5 degerinde sabitlendi burada."
        index = text.index("5.5") + 1
        self.assertTrue(rule.is_decimal_point(text, index))

    def test_sentence_cut_keeps_decimal_intact(self):
        text = ("Olcu degeri 5.5 olarak kaydedildi ve sistem kararli calisti. "
                "Ikinci cumle burada basliyor ve uzayarak devam ediyor.")
        cut = rule.sentence_cut(text, 120)
        self.assertGreater(cut, 0)
        head = text[:cut]
        self.assertIn("5.5", head)
        self.assertFalse(head.rstrip().endswith("5."),
                         f"ondalikta kesildi: {head[-20:]!r}")
        # Pencere icindeki en son gercek cumle sonu secilir.
        self.assertTrue(head.rstrip().endswith("ediyor."))

    def test_forward_to_sentence_end_skips_decimal(self):
        text = ("Olcu degeri 5.5 olarak kaydedildi ve sistem kararli calisti. "
                "Sonraki asama burada baslar.")
        end = ew._forward_to_sentence_end(text, text.index("Olcu"), len(text))
        self.assertEqual(text[:end],
                         "Olcu degeri 5.5 olarak kaydedildi ve sistem kararli calisti.")

    def test_rewind_skips_decimal_point(self):
        text = "Pump version 5.5 stabilizes flow here. Next stage begins here."
        pos = text.index("flow")
        self.assertEqual(ew._rewind_to_sentence_start(text, pos, 0), 0)

    def test_edge_helpers_do_not_split_inside_url(self):
        body = ("Ilk cumle burada biter. "
                "Bkz https://ornek-sunucu.example.com/yol/adim detayi ve devam eder. "
                "Son cumle burada.")
        # URL tasiyan cumlenin icinden baslayan geri-sarim cumle basina doner,
        # URL ortasinda bir noktada durmaz.
        start = ew._rewind_to_sentence_start(body, body.index("detayi"), 0)
        self.assertEqual(start, body.index("Bkz"))
        # URL'den sonraki gercek cumle basi bulunur.
        self.assertEqual(ew._rewind_to_sentence_start(body, body.index("Son"), 0),
                         body.index("Son"))
        end = ew._forward_to_sentence_end(body, body.index("detayi"), len(body))
        self.assertIn("https://ornek-sunucu.example.com/yol/adim", body[:end])
        self.assertTrue(body[:end].rstrip().endswith("eder."))

    def test_window_keeps_decimal_and_url_at_fitting_budgets(self):
        anchor = ("Zebra kivi mango olcu degeri 5.5 olarak kaydedildi ve "
                  "detay https://ornek-sunucu.example.com/yol/adim adresinde duruyor.")
        body = ("# Baslik\n\n" + PAD * 30 + anchor + " " + PAD * 30 + "\n")
        query = "zebra kivi mango olcu degeri kaydedildi adim"
        for budget in (600, 3000):
            result = window(body, query, max_chars=budget)
            self.assertIn("5.5", result["text"],
                          f"butce {budget}: ondalik dustu")
            self.assertIn("https://ornek-sunucu.example.com/yol/adim",
                          result["text"],
                          f"butce {budget}: URL parcalandi")
            self.assertLessEqual(len(result["text"]), budget)


class DiversityReserveTests(unittest.TestCase):
    """(c) 10+ ozdes kopya + 2 distinct havuzda cesitlilik rezervi."""

    WIDTH = nr.DIVERSITY_WINDOW
    CAP = nr.MAX_PER_SHA_IN_WINDOW

    def crowded_pool(self):
        pool = ([{"path": f"docs/copy{i:02d}.md", "sha256": "c" * 64}
                 for i in range(10)]
                + [{"path": "docs/distinctA.md", "sha256": "a" * 64},
                   {"path": "docs/distinctB.md", "sha256": "b" * 64}])
        return pool

    def test_diversify_reserves_head_slots_for_distinct_groups(self):
        pool = self.crowded_pool()
        ordered = [item["path"] for item in nr.diversify(pool)]
        head = ordered[:self.WIDTH]
        # Iki distinct grup da ilk WIDTH yuvada yer bulur; kopya kalabaligi
        # onlari disari itemez. (WIDTH disi kalan yuva, tasarim geregi kuyruk
        # tasmasidir; ic kafa CAP ile sinirlidir.)
        self.assertIn("docs/distinctA.md", head)
        self.assertIn("docs/distinctB.md", head)
        self.assertLess(ordered.index("docs/distinctA.md"), self.WIDTH)
        self.assertLess(ordered.index("docs/distinctB.md"), self.WIDTH)

    def test_diversify_never_drops_or_duplicates(self):
        pool = self.crowded_pool()
        ordered = nr.diversify(pool)
        self.assertEqual(sorted(item["path"] for item in ordered),
                         sorted(item["path"] for item in pool))
        self.assertEqual(len(ordered), len(pool))

    def test_diversify_keeps_copy_order_stable(self):
        pool = self.crowded_pool()
        ordered = [item["path"] for item in nr.diversify(pool)]
        copies = [p for p in ordered if "/copy" in p]
        self.assertEqual(copies, sorted(copies))

    def test_ranked_head_keeps_distinct_groups_visible(self):
        pool = self.crowded_pool()
        bodies = {item["path"]: "# marker alfa beta ortak kayit metni burada"
                  for item in pool}
        bodies["docs/distinctA.md"] = "# marker alfa beta [[docs/targetX]]"
        bodies["docs/targetX.md"] = "# hedef alfa beta ozet"
        ranked = nr.rank(pool + [{"path": "docs/targetX.md",
                                  "sha256": "t" * 64}],
                         bodies, "marker alfa beta sorgu")
        head = [item["path"] for item in ranked[:self.WIDTH]]
        self.assertIn("docs/distinctA.md", head)
        self.assertEqual(len(ranked), len(pool) + 1)
        for position, item in enumerate(pool, 1):
            signals = next(r["rank_signals"] for r in ranked
                           if r["path"] == item["path"])
            self.assertEqual(signals["lexical_rank"], position)


class DegenerateInputCrashTests(unittest.TestCase):
    """(d) Bos / tek-karakter / yalnizca-noktalama girdilerinde cokmesizlik."""

    def test_sentence_rule_degenerate_inputs(self):
        self.assertEqual(rule.clean_sentence_boundary("", 180), "")
        self.assertEqual(rule.sentence_cut("", 180), -1)
        self.assertEqual(rule.sentence_cut("x", 180), -1)
        self.assertFalse(rule.has_sentence_end(""))
        self.assertFalse(rule.has_sentence_end("   "))
        self.assertFalse(rule.is_record_text(""))
        self.assertFalse(rule.is_record_text("   "))
        # Tek karakter / noktalama cokmemeli ve butceyi asmamali.
        for text in ("a", ".", "...", "... !!! ???", ".,!?"):
            out = rule.clean_sentence_boundary(text, 180)
            self.assertIsInstance(out, str)
            self.assertLessEqual(len(out), 180)

    def test_query_terms_degenerate_inputs(self):
        self.assertEqual(ms.query_terms("", sentence=True), [])
        self.assertEqual(ms.query_terms("... !!!", sentence=True), [])
        self.assertEqual(ms.normalize(""), "")

    def test_excerpt_degenerate_inputs(self):
        details = ms.excerpt_details("", "zebra kivi mango", sentence=True)
        self.assertEqual(details["text"], "")
        self.assertIsNone(details["offset"])
        self.assertIsInstance(
            ms.excerpt_details("Govde metni burada duruyor.", "", sentence=True)["text"], str)
        self.assertIsInstance(
            ms.excerpt_details("Govde metni burada duruyor.", "... !!!", sentence=True)["text"], str)

    def test_window_degenerate_inputs(self):
        for body in ("", "a", "x", "... !!! ???", ".,!?"):
            result = window(body, "zebra kivi mango", max_chars=300)
            self.assertIsInstance(result["text"], str)
            self.assertLessEqual(len(result["text"]), 300)
            if result["text"]:
                self.assertEqual(result["text"],
                                 body[result["start_offset"]:result["end_offset"]])

    def test_windows_degenerate_inputs(self):
        for body in ("", "a", "... !!! ???"):
            result = windows(body, "zebra kivi mango", max_chars=300)
            total = (len(result["primary"]["text"])
                     + sum(len(item["text"]) for item in result["additional"]))
            self.assertLessEqual(total, 300)
            self.assertEqual(total, result["exposed_source_chars"])

    def test_rank_degenerate_inputs(self):
        self.assertEqual(nr.diversify([]), [])
        self.assertEqual(nr.rank([], {}, "zebra kivi mango sorgu"), [])
        self.assertEqual(ew._rewind_to_sentence_start("", 0, 0), 0)
        self.assertEqual(ew._forward_to_sentence_end("", 0, 0), 0)
        self.assertLessEqual(ew._fit_end_to_boundary("abc def", 1, 0), 1)

    def test_window_rejects_nonpositive_budget(self):
        with self.assertRaises(ValueError):
            window("Govde metni burada.", "zebra kivi mango", max_chars=0)


class BudgetBoundTests(unittest.TestCase):
    """(e) Butce sinirlarinda (300/600/3000) tasma yoklugu."""

    def test_windows_respects_all_budgets(self):
        sentences = " ".join(
            f"Quartz vapor sentence number {i} with calibration detail here."
            for i in range(200))
        body = "quartz vapor calibration overview. " + sentences
        query = "quartz vapor calibration"
        for budget in (300, 600, 3000):
            result = windows(body, query, max_chars=budget)
            for passage in [result["primary"], *result["additional"]]:
                self.assertLessEqual(len(passage["text"]), budget,
                                     f"butce {budget} asildi")
                self.assertEqual(passage["text"],
                                 body[passage["start_offset"]:passage["end_offset"]])
                if passage["end_offset"] < len(body):
                    self.assertFalse(
                        _mid_word_cut(body, passage["end_offset"]),
                        f"butce {budget}: kelime ortasinda kesim")
            total = (len(result["primary"]["text"])
                     + sum(len(item["text"]) for item in result["additional"]))
            self.assertLessEqual(total, budget)

    def test_window_respects_all_budgets(self):
        body = _huge_single_paragraph()
        for budget in (300, 600, 3000):
            result = window(body, QUERY, max_chars=budget)
            self.assertLessEqual(len(result["text"]), budget)

    def test_sentence_boundary_respects_all_budgets(self):
        samples = ("x " * 200, "a" * 400, "Test. " + "b" * 400,
                   "Surum 5.5 ile kurulum yapildi. " + "b" * 300,
                   "word " * 60, "z" * 300)
        for text in samples:
            for budget in (300, 600, 3000):
                out = rule.clean_sentence_boundary(text, budget)
                self.assertLessEqual(len(out), budget,
                                     f"butce {budget} asildi")
                if out:
                    self.assertTrue(rule.is_record_text(out),
                                    f"butce {budget}: cikti okuma kapisindan gecemedi")


if __name__ == "__main__":
    unittest.main()
