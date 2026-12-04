"""Read metadata without importing ML libraries; publish versions atomically."""
import json
import os
from pathlib import Path

from f1_predictor.domain import DataValidationError


def version_directory(model_dir: Path, version: str) -> Path:
    if not version or Path(version).name != version or version in {".", ".."}:
        raise DataValidationError("Invalid model version")
    return model_dir / version


def active_metadata(model_dir: Path) -> dict | None:
    pointer = model_dir / "active"
    if not pointer.exists():
        return None
    directory = version_directory(model_dir, pointer.read_text(encoding="utf-8").strip())
    return json.loads((directory / "metadata.json").read_text(encoding="utf-8"))


def activate_version(model_dir: Path, version: str) -> None:
    directory = version_directory(model_dir, version)
    for name in ("metadata.json", "model.ubj", "preprocessor.joblib"):
        if not (directory / name).is_file():
            raise DataValidationError(f"Incomplete model version: {name}")
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    if metadata.get("version") != version:
        raise DataValidationError("Model version does not match metadata")
    temporary = model_dir / "active.tmp"
    temporary.write_text(version, encoding="utf-8")
    os.replace(temporary, model_dir / "active")
