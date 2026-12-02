"""Versioned literal helpers, safe with a preloaded legacy memory_search module."""
import re

# Conservative literal suffix variants for natural-language queries. No synonym
# inference, code-identifier rewriting, or change to exact one/two-token lookup.
# Chains are stripped longest-first to a fixpoint so inflected forms meet
# (e.g. cihazdaki->cihaz, surumu->surum); the length guard blocks short stems.
TURKISH_SUFFIXES = ('larindan','lerinden','larinin','lerinin','larina','lerine','larini','lerini',
                    'larinda','lerinde','larin','lerin','lari','leri','inda','inde','daki','deki','taki','teki',
                    'lığı','liği','luğu','lüğü',
                    'lik','lık','luk','lük','inden','indan','inin','unun','inde','inda','ini','unu',
                    'ın','in','un','ün','ı','i','u','ü')

def term_root(word: str) -> str:
    if not word.isalpha(): return word
    while True:
        for suffix in TURKISH_SUFFIXES:
            if word.endswith(suffix) and len(word)-len(suffix)>=4:
                word = word[:-len(suffix)]
                break
        else:
            return word


def literal_words(text: str, normalize) -> set[str]:
    return {term_root(word) for word in re.findall(r'\w+', normalize(text))}


