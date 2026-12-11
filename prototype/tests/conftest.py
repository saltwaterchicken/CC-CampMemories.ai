import pytest


@pytest.fixture(autouse=True)
def no_describer(monkeypatch):
    """Tests never load the describing model (5.8 GB, minutes per clip): describing is off unless a test turns
    it on with its own stand-in."""
    from campmemories import describe
    monkeypatch.setattr(describe, "available", lambda: False)
