from __future__ import annotations

import pytest

from src.i18n import set_language


@pytest.fixture(autouse=True)
def _reset_default_language():
    """Keep tests isolated from global language switches (default is English in v1.0.2)."""
    set_language("en")
    yield
    set_language("en")
