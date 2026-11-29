"""Model prices, read from a JSON file that can be edited while the app runs.

The file lives outside the application code, so a price change needs no new image: mount
its folder into the container.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.config.logger import get_logger
from app.config.models import ALLOWED_MODELS

logger = get_logger(__name__)

DEFAULT_PRICES_FILE = (
    Path(__file__).resolve().parents[2] / "config" / "model_prices.json"
)


class PricingError(Exception):
    """The price file is missing or invalid."""


class _Strict(BaseModel):
    # An unknown key is probably a typo, which would otherwise be ignored silently
    model_config = ConfigDict(extra="forbid", frozen=True)


class Rates(_Strict):
    """USD per million tokens."""

    input: float = Field(ge=0, allow_inf_nan=False, strict=True)
    cache_read: float = Field(ge=0, allow_inf_nan=False, strict=True)
    cache_write: float = Field(ge=0, allow_inf_nan=False, strict=True)
    output: float = Field(ge=0, allow_inf_nan=False, strict=True)


class LongContextRates(Rates):
    # These rates apply to the whole call when all its input tokens, cached ones
    # included, are more than this
    above_input_tokens: int = Field(gt=0, strict=True)


class ModelPrices(Rates):
    long_context: LongContextRates | None = None


class PriceTable(_Strict):
    currency: str = Field(pattern="^USD$")
    unit: str = Field(pattern="^per_million_tokens$")
    updated_at: str
    # provider -> model -> prices
    models: dict[str, dict[str, ModelPrices]]

    @model_validator(mode="after")
    def must_price_every_allowed_model(self):
        missing = [
            f"{provider}/{model}"
            for provider, allowed in ALLOWED_MODELS.items()
            for model in allowed
            if model not in self.models.get(provider, {})
        ]
        if missing:
            raise ValueError(f"prices are missing for: {', '.join(missing)}")
        return self


def load_price_table(path: Path) -> PriceTable:
    try:
        return PriceTable.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValidationError) as exc:
        raise PricingError(f"Cannot load model prices from {path}: {exc}") from exc


class PriceCatalog:
    """The current prices. The file is read again when it changes.

    An invalid or missing file stops the app at startup. Later, the last valid prices are
    kept and the error is logged once per change.
    """

    def __init__(self, path: Path):
        self.path = path
        self._signature = self._read_signature()
        self._table = load_price_table(path)

    def _read_signature(self) -> tuple[int, int, int] | None:
        try:
            stat = self.path.stat()
        except OSError:
            return None
        # The inode changes when an editor replaces the file
        return stat.st_mtime_ns, stat.st_size, stat.st_ino

    def _reload_if_changed(self) -> None:
        signature = self._read_signature()
        if signature == self._signature:
            return
        self._signature = signature
        try:
            self._table = load_price_table(self.path)
        except PricingError as exc:
            # The message describes the price file only, never client content
            logger.error("model_prices_reload_failed", reason=str(exc))
        else:
            logger.info("model_prices_reloaded", updated_at=self._table.updated_at)

    def get(self, provider: str, model: str) -> ModelPrices | None:
        """Prices of a model, or None when it has none, as the mock does."""
        self._reload_if_changed()
        return self._table.models.get(provider, {}).get(model)
