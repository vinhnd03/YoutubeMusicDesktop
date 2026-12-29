from __future__ import annotations

from src.i18n.en import STRINGS_EN
from src.i18n.vi import STRINGS_VI

VALID_LANGUAGES = ("vi", "en")

_CATALOGS: dict[str, dict[str, str]] = {
    "vi": STRINGS_VI,
    "en": STRINGS_EN,
}

_current_language = "en"


def set_language(lang: str) -> str:
    """Set active UI language ('en' or 'vi'); falls back to 'en' for unknown values."""
    global _current_language
    normalized = str(lang or "en").strip().lower()
    _current_language = normalized if normalized in _CATALOGS else "en"
    return _current_language


def get_language() -> str:
    return _current_language


def tr(key: str, **kwargs: object) -> str:
    """Look up localized string with fallback current_lang -> en -> vi -> key."""
    catalog = _CATALOGS.get(_current_language, STRINGS_EN)
    template = catalog.get(key)
    if template is None:
        template = STRINGS_EN.get(key)
    if template is None:
        template = STRINGS_VI.get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return template
    return template
