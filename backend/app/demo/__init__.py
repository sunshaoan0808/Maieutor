"""Localized demo fixtures with identical keys and relationships."""
from .seed_zh import SEED_ZH
from .seed_en import SEED_EN

def get_seed(locale: str) -> dict[str, str]:
    return SEED_EN if locale == "en-US" else SEED_ZH
