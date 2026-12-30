"""Local, disposable development artifacts. Never used by prove or replay."""
from __future__ import annotations

import ctypes
import hashlib
import json
import sqlite3
import sys
import zlib
from functools import cache
from pathlib import Path

import z3

from .proof.crosscheck import require_cvc5
from .sbc import D3DCompiler


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def key(*parts) -> str:
    return digest(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode())


@cache
def frontend() -> str:
    root = Path(__file__).parent
    return key(sys.version, {name: digest((root / name).read_bytes()) for name in (
        "hlsl.py", "features.py", "slice_hlsl.py", "specialize_calls.py", "iteration.py",
    )})


@cache
def toolchain(strict: bool) -> tuple[str, str]:
    # Hash the actual loaded DLL, including its reflection implementation.
    compiler = D3DCompiler()
    path = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetModuleFileNameW(
        ctypes.c_void_p(compiler.dll._handle), path, len(path)
    )
    if not 0 < length < len(path):
        raise RuntimeError("Cannot identify the loaded FXC DLL")
    root = Path(__file__).parent
    paths = [root / name for name in ("sbc.py", "reflect.py", "dxbc.py", "dataflow.py",
                                      "loop_values.py", "artifacts.py")]
    paths.extend((root / "proof").glob("*.py"))
    hashes = {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in paths}
    fxc = key(digest(Path(path.value).read_bytes()), hashes["sbc.py"])
    validator = key(fxc, hashes, sys.version, z3.get_full_version(),
                    require_cvc5().__version__ if strict else None)
    return fxc, validator


@cache
def order_writer() -> str:
    """Keep raw FXC results reusable if only the optional writer changes."""
    from .dxbc_writer import library_path

    root = Path(__file__).parent
    library = library_path()
    return key(digest((root / "operand_order.py").read_bytes()),
               digest((root / "dxbc_writer.py").read_bytes()),
               digest(library.read_bytes()) if library.is_file() else None)


class Artifacts:
    """One SQLite connection per process. Each write is a restart checkpoint."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS artifacts (kind TEXT, id TEXT, checksum TEXT, "
            "data BLOB, PRIMARY KEY(kind,id)) WITHOUT ROWID"
        )

    def close(self):
        self.db.close()

    def get(self, kind: str, entry: str) -> bytes | None:
        row = self.db.execute(
            "SELECT checksum,data FROM artifacts WHERE kind=? AND id=?", (kind, entry)
        ).fetchone()
        if row and row[0] == key(kind, entry, digest(row[1])):
            return row[1]
        return None

    def put(self, kind: str, entry: str, data: bytes):
        self.db.execute("INSERT OR REPLACE INTO artifacts VALUES(?,?,?,?)",
                        (kind, entry, key(kind, entry, digest(data)), data))

    def read(self, kind: str, entry: str):
        data = self.get(kind, entry)
        return json.loads(zlib.decompress(data)) if data is not None else None

    def write(self, kind: str, entry: str, value):
        self.put(kind, entry, zlib.compress(json.dumps(value, separators=(",", ":")).encode(), 1))
