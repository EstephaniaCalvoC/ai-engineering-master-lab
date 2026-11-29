import json
import logging
import os

import pytest

from app.config.models import ALLOWED_MODELS
from app.config.pricing import DEFAULT_PRICES_FILE, PriceCatalog, PricingError
from tests.helpers.logs import events_named


def price_data() -> dict:
    return json.loads(DEFAULT_PRICES_FILE.read_text())


@pytest.fixture
def price_file(tmp_path):
    path = tmp_path / "prices.json"
    path.write_text(json.dumps(price_data()))
    return path


def rewrite(path, content: str) -> None:
    path.write_text(content)
    # Make sure the change is visible even on a file system with coarse timestamps
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))


def test_repo_price_file_covers_every_allowed_model():
    catalog = PriceCatalog(DEFAULT_PRICES_FILE)

    for provider, models in ALLOWED_MODELS.items():
        for model in models:
            assert catalog.get(provider, model) is not None


def test_unknown_model_has_no_prices(price_file):
    assert PriceCatalog(price_file).get("mock", "mock-1") is None


def test_a_price_change_applies_without_a_restart(price_file):
    catalog = PriceCatalog(price_file)
    data = price_data()
    data["models"]["anthropic"]["claude-sonnet-5-5"]["input"] = 3.5

    rewrite(price_file, json.dumps(data))

    assert catalog.get("anthropic", "claude-sonnet-5-5").input == 3.5


def _without_a_model(data):
    del data["models"]["openai"]["gpt-6-luna"]


def _negative_price(data):
    data["models"]["openai"]["gpt-6-luna"]["output"] = -1.0


def _text_price(data):
    data["models"]["openai"]["gpt-6-luna"]["output"] = "0.5"


def _misspelled_key(data):
    data["models"]["openai"]["gpt-6-luna"]["long_contex"] = None


def _wrong_unit(data):
    data["unit"] = "per_thousand_tokens"


BAD_CHANGES = [
    _without_a_model,
    _negative_price,
    _text_price,
    _misspelled_key,
    _wrong_unit,
]


@pytest.mark.parametrize("change", BAD_CHANGES)
def test_invalid_file_is_rejected_at_startup(price_file, change):
    data = price_data()
    change(data)
    price_file.write_text(json.dumps(data))

    with pytest.raises(PricingError):
        PriceCatalog(price_file)


def test_missing_file_is_rejected_at_startup(tmp_path):
    with pytest.raises(PricingError):
        PriceCatalog(tmp_path / "missing.json")


@pytest.mark.parametrize("broken", ["{not json", None])
def test_broken_edit_keeps_the_last_prices_and_logs_once(price_file, caplog, broken):
    catalog = PriceCatalog(price_file)
    if broken is None:
        price_file.unlink()
    else:
        rewrite(price_file, broken)

    with caplog.at_level(logging.INFO):
        first = catalog.get("anthropic", "claude-sonnet-5-5")
        second = catalog.get("anthropic", "claude-sonnet-5-5")

    assert first.input == second.input == 2.0
    assert len(events_named(caplog, "model_prices_reload_failed")) == 1

    # A later valid edit is picked up
    price_file.write_text(json.dumps(price_data(), indent=4))
    assert catalog.get("anthropic", "claude-sonnet-5-5").input == 2.0
