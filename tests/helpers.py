"""Shared test setup: every test gets its own empty data folder and no background Claude."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "tiered-memory" / "scripts"
sys.path.insert(0, str(SCRIPTS))


class DataDirTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="tm-test-"))
        self._env = {k: os.environ.get(k) for k in ("TIERED_MEMORY_FILE", "TIERED_MEMORY_MODEL", "PATH")}
        os.environ["TIERED_MEMORY_FILE"] = str(self.dir / "memory.json")
        os.environ["TIERED_MEMORY_MODEL"] = "none/none"      # no embedding model in tests
        (self.dir / "config.json").write_text(
            '{"ai_extract": false, "cleanup_hours": 99999, "claude_path": "/nonexistent/claude"}',
            encoding="utf-8")
        import embed
        embed._EMBEDDER, embed._TRIED = None, True              # never load or download a model

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir, ignore_errors=True)


class Clock:
    """A controllable clock for TieredMemory(clock=...)."""
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def days(self, n: float) -> None:
        self.t += n * 86400
