"""An offline landing page that follows the catalogs of local shader libraries."""

from __future__ import annotations

import json
import os
import tempfile
from importlib.resources import files
from pathlib import Path
from urllib.parse import quote

from .publish import publish_new
from .reconstruct import ToolchainError


def write_standings(output: Path, libraries: list[tuple[str, Path]]) -> Path:
    """Bind library locations once. Reopening index.html reads the current exports."""
    if not libraries:
        raise ToolchainError("specify at least one shader library")
    if output.is_symlink() or output.exists():
        raise ToolchainError(f"output path already exists: {output}")
    output = output.resolve()
    locations = []
    labels = set()
    for label, root in libraries:
        label = label.strip()
        if not label or label.casefold() in labels:
            raise ToolchainError("library names must be nonempty and distinct")
        labels.add(label.casefold())
        root = root.resolve()
        for name in ("index.html", "_reader/catalog.js", "proofs.json"):
            if not (root / name).is_file():
                raise ToolchainError(f"missing {root / name}, use an export made with --viewer")
        try:
            relative = Path(os.path.relpath(root, output)).as_posix()
            url = quote(relative, safe="/")
        except ValueError:  # Libraries on another Windows drive need a file URI.
            url = root.as_uri()
        locations.append({"label": label, "url": url})

    template = files("shader_toolchain").joinpath("standings.html").read_text(encoding="utf-8")
    config = json.dumps(locations, ensure_ascii=True).replace("<", r"\u003c")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "standings"
        stage.mkdir()
        (stage / "index.html").write_text(
            template.replace("/*LIBRARIES*/[]", config), encoding="utf-8", newline="\n",
        )
        publish_new(stage, output)
    return output / "index.html"
