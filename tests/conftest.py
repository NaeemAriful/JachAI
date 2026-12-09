# runs before every test: never call the real gemini api from tests
# (tests that need "gemini" replace it with a fake themselves)
import pytest

import extractor


@pytest.fixture(autouse=True)
def no_real_ai(monkeypatch):
    monkeypatch.setattr(extractor, "ai_is_available", lambda: False)
