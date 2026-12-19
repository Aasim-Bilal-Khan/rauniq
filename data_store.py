"""JSON data loading, caching, and atomic persistence for Rauniq."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"


class DataStore:
    """Loads JSON datasets once, caches them, and writes campaigns safely."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
        self._merchants: list[dict[str, Any]] | None = None
        self._customers: list[dict[str, Any]] | None = None
        self._offers: list[dict[str, Any]] | None = None
        self._redemptions: list[dict[str, Any]] | None = None
        self._campaigns: list[dict[str, Any]] | None = None

    def _read_json(self, filename: str) -> Any:
        path = self.data_dir / filename
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write_json_atomic(self, filename: str, payload: Any) -> None:
        """Write JSON to a temp file in the same directory, then atomically replace."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        target = self.data_dir / filename
        fd, tmp_path = tempfile.mkstemp(prefix=f".{filename}.", suffix=".tmp", dir=self.data_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, target)
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

    def reload(self) -> None:
        """Clear all cached datasets so the next access reads from disk."""
        self._merchants = None
        self._customers = None
        self._offers = None
        self._redemptions = None
        self._campaigns = None

    @property
    def merchants(self) -> list[dict[str, Any]]:
        if self._merchants is None:
            self._merchants = self._read_json("merchants.json")
        return self._merchants

    @property
    def customers(self) -> list[dict[str, Any]]:
        if self._customers is None:
            self._customers = self._read_json("customers.json")
        return self._customers

    @property
    def offers(self) -> list[dict[str, Any]]:
        if self._offers is None:
            self._offers = self._read_json("offers.json")
        return self._offers

    @property
    def redemptions(self) -> list[dict[str, Any]]:
        if self._redemptions is None:
            self._redemptions = self._read_json("redemptions.json")
        return self._redemptions

    @property
    def campaigns(self) -> list[dict[str, Any]]:
        if self._campaigns is None:
            path = self.data_dir / "campaigns.json"
            self._campaigns = self._read_json("campaigns.json") if path.exists() else []
        return self._campaigns

    def get_merchant(self, merchant_id: str) -> dict[str, Any] | None:
        """Return a merchant dict by ID, or None if not found."""
        for merchant in self.merchants:
            if merchant["id"] == merchant_id:
                return merchant
        return None

    def save_campaigns(self, campaigns: list[dict[str, Any]]) -> None:
        """Persist the full campaigns list atomically and update the cache."""
        self._write_json_atomic("campaigns.json", campaigns)
        self._campaigns = list(campaigns)

    def add_campaign(self, campaign: dict[str, Any]) -> dict[str, Any]:
        """Append a campaign record and persist safely."""
        updated = list(self.campaigns)
        updated.append(campaign)
        self.save_campaigns(updated)
        return campaign

    def reset_campaigns(self) -> None:
        """Clear all saved campaigns."""
        self.save_campaigns([])


_default_store = DataStore()


def get_store() -> DataStore:
    """Return the active module-level DataStore instance."""
    return _default_store


def set_store(store: DataStore) -> None:
    """Replace the module-level DataStore instance (used in tests)."""
    global _default_store
    _default_store = store
