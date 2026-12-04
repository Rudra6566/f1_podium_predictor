"""Paths are explicit so tests and future API workers share the same setup."""

import os
from dataclasses import dataclass
from pathlib import Path

MIN_SEASON = 1995  # Same historical cutoff as the original wrangling notebook.


@dataclass(frozen=True)
class Settings:
    data_dir: Path

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(Path(os.environ.get("F1_DATA_DIR", ".runtime")).resolve())

    @property
    def database_path(self) -> Path:
        return self.data_dir / "f1.sqlite3"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "fastf1-cache"

