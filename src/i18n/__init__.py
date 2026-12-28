from __future__ import annotations

from src.i18n.en import STRINGS_EN
from src.i18n.vi import STRINGS_VI

VALID_LANGUAGES = ("vi", "en")

_CATALOGS: dict[str, dict[str, str]] = {
    "vi": STRINGS_VI,
    "en": STRINGS_EN,
}

_current_language = "vi"


def set_language(lang: str) -> str:
    """Set active UI language ('vi' or 'en'); falls back to 'vi' for unknown values."""
    global _current_language
    normalized = str(lang or "vi").strip().lower()
    _current_language = normalized if normalized in _CATALOGS else "vi"
    return _current_language


def get_language() -> str:
    return _current_language


def tr(key: str, **kwargs: object) -> str:
    """Look up localized string with fallback current_lang -> vi -> key."""
    catalog = _CATALOGS.get(_current_language, STRINGS_VI)
    template = catalog.get(key)
    if template is None:
        template = STRINGS_VI.get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return template
    return template
