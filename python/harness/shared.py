"""Files at the repo root: prompts, fixtures, golden cases and SQL schemas."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYTHON_DIR = ROOT / "python"  # traces.db, memory.db and baseline.json live here


def read_shared(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")
