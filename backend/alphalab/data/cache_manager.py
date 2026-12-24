"""Cache manager for storing and retrieving downloaded market data."""

import functools
import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

from ..utils.logger import setup_logger

logger = setup_logger("alphalab.cache")


def _locked(method):
    """The API serves requests in several threads, which share one cache."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class CacheManager:
    """Manages local file-based caching of market data to avoid redundant API calls."""

    def __init__(self, cache_dir: str = "data/cache", expiry_hours: float = 24):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.expiry_seconds = expiry_hours * 3600
        self._lock = threading.RLock()
        self._meta_path = self.cache_dir / "_meta.json"
        self._meta = self._load_meta()

    def _load_meta(self) -> dict:
        if self._meta_path.exists():
            try:
                with open(self._meta_path) as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning(
                    "Cache metadata at %s is corrupt or unreadable (%s) - "
                    "starting with empty cache. Run clear_expired() to clean up.",
                    self._meta_path,
                    exc,
                )
                # Rename the corrupt file rather than silently deleting it
                corrupt_path = self._meta_path.with_suffix(".json.corrupt")
                try:
                    self._meta_path.rename(corrupt_path)
                    logger.info("Corrupt metadata saved to %s", corrupt_path)
                except OSError:
                    pass
        return {}

    def _save_meta(self):
        # Replaced in one step: a process that ends here must not leave half a file.
        partial = self._meta_path.with_suffix(".tmp")
        with open(partial, "w") as f:
            json.dump(self._meta, f, indent=2)
        os.replace(partial, self._meta_path)

    @staticmethod
    def _cache_key(ticker: str, interval: str, start: str, end: str) -> str:
        raw = f"{ticker}_{interval}_{start}_{end}"
        return hashlib.md5(raw.encode()).hexdigest()

    @_locked
    def get(
        self, ticker: str, interval: str, start: str, end: str
    ) -> Optional[pd.DataFrame]:
        """Retrieve cached data if it exists and hasn't expired."""
        key = self._cache_key(ticker, interval, start, end)
        entry = self._meta.get(key)
        if entry is None:
            return None

        age = time.time() - entry["timestamp"]
        if age > self.expiry_seconds:
            logger.debug("Cache expired for %s (age=%.0fs)", ticker, age)
            self.invalidate(ticker, interval, start, end)
            return None

        path = self.cache_dir / f"{key}.parquet"
        if not path.exists():
            return None

        try:
            data = pd.read_parquet(path)
        except Exception as exc:
            logger.warning("Cached data for %s is unreadable: %s", ticker, exc)
            self.invalidate(ticker, interval, start, end)
            return None
        logger.debug("Cache hit for %s", ticker)
        return data

    @_locked
    def put(
        self,
        ticker: str,
        interval: str,
        start: str,
        end: str,
        data: pd.DataFrame,
    ):
        """Store data in cache with current timestamp."""
        key = self._cache_key(ticker, interval, start, end)
        path = self.cache_dir / f"{key}.parquet"
        partial = path.with_suffix(".tmp")
        data.to_parquet(partial)
        os.replace(partial, path)
        first_bar = (
            data.index.min() if isinstance(data.index, pd.DatetimeIndex) else None
        )
        last_bar = (
            data.index.max() if isinstance(data.index, pd.DatetimeIndex) else None
        )
        self._meta[key] = {
            "ticker": ticker,
            "interval": interval,
            "start": start,
            "end": end,
            "actual_start_date": (
                first_bar.date().isoformat() if pd.notna(first_bar) else None
            ),
            "actual_end_date": (
                last_bar.date().isoformat() if pd.notna(last_bar) else None
            ),
            "timestamp": time.time(),
            "records": len(data),
        }
        self._save_meta()
        logger.debug("Cached %d records for %s", len(data), ticker)

    @_locked
    def invalidate(self, ticker: str, interval: str, start: str, end: str):
        """Remove a specific cache entry."""
        key = self._cache_key(ticker, interval, start, end)
        path = self.cache_dir / f"{key}.parquet"
        if path.exists():
            path.unlink()
        self._meta.pop(key, None)
        self._save_meta()

    @_locked
    def list_cached(self) -> list[dict]:
        """Return metadata for all cached entries.

        Field names match the `start_date`/`end_date` convention used by every
        other API endpoint, rather than the internal meta dict's `start`/`end`/
        `timestamp` keys used by get()/put()/clear_expired().
        """
        return [
            {
                "ticker": v["ticker"],
                "interval": v["interval"],
                "start_date": v["start"],
                "end_date": v["end"],
                "actual_start_date": v.get("actual_start_date"),
                "actual_end_date": v.get("actual_end_date"),
                "records": v["records"],
                "last_updated": datetime.fromtimestamp(
                    v["timestamp"], tz=timezone.utc
                ).isoformat(),
                "key": k,
            }
            for k, v in self._meta.items()
            if (self.cache_dir / f"{k}.parquet").exists()
        ]

    @_locked
    def clear_expired(self) -> int:
        """Remove all expired entries. Returns count removed."""
        now = time.time()
        expired = [
            k
            for k, v in self._meta.items()
            if now - v["timestamp"] > self.expiry_seconds
        ]
        for key in expired:
            path = self.cache_dir / f"{key}.parquet"
            if path.exists():
                path.unlink()
            del self._meta[key]
        if expired:
            self._save_meta()
            logger.info("Cleared %d expired cache entries", len(expired))
        return len(expired)
