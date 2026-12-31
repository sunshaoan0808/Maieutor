"""Shared matching for candidate topics in multilingual learning goals."""
import re
import unicodedata
from functools import lru_cache


@lru_cache(maxsize=128)
def _topic_pattern(terms: tuple[str, ...]) -> re.Pattern:
    # Chinese often directly abuts an acronym. ASCII words must still be whole
    # tokens, even when the goal contains a path, hyphen or underscore.
    variants = [
        (r"(?<![a-z0-9])" if term[0].isascii() else "") + re.escape(term)
        + (r"(?![a-z0-9])" if term[-1].isascii() else "")
        for term in terms
    ]
    return re.compile("|".join(variants), re.I)


def mentions(text: str, terms: tuple[str, ...]) -> bool:
    return bool(_topic_pattern(terms).search(unicodedata.normalize("NFKC", text)))
