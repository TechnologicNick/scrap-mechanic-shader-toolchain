"""Development snapshots for the offline viewer. Each revision stands on its own."""
from __future__ import annotations

import json
import tempfile
from collections import defaultdict, deque
from pathlib import Path

from .artifacts import digest, frontend, key
from .export import _export_one
from .hlsl import SharedModule
from .iteration import _bodies, _run
from .proof.batch import Comparison
from .proof.solver import Evidence, SUCCESS
from .publish import publish_new
from .reconstruct import ToolchainError
from .viewer import _publish, prepare_viewer


def _prepared(store, version, semantic, selected, root):
    groups = defaultdict(list)
    for row in selected:
        groups[row["source_name"]].append(row)
    index = []
    for name, group in groups.items():
        module = SharedModule.read(semantic, name)
        snapshot = key(frontend(), version, digest(module.expanded.encode()))
        hits, missing, keys = {}, [], {}
        for row in group:
            selector = row["selector"]
            keys[selector] = key(snapshot, selector, row["entry_point"], row["defines"])
            hit = store.get("body", keys[selector])
            if hit is None:
                missing.append(row)
            else:
                hits[selector] = hit.decode()
        if missing:
            for selector, body in _bodies(module, missing, False).items():
                store.put("body", keys[selector], body.encode())
                hits[selector] = body
        for row in group:
            index.append(_export_one(root, row, hits[row["selector"]]))
    (root / "index.json").write_text(json.dumps({"format_version": 1, "shaders": index}, indent=2)
                                     + "\n", encoding="utf-8")
    return index


def render(destination, corpus, store, path, versions, options, records, selected, pool, jobs, stats, semantic):
    """Check the exact files the viewer will offer for download."""
    destination = destination.resolve()
    if destination.exists() or destination.is_relative_to(corpus):
        raise ToolchainError(f"preview needs a new directory outside the corpus: {destination}")
    if any(Path(r["semantic_hlsl_path"]) != Path("semantic") / (r["source_name"] + ".hlsl")
           for r in selected):
        raise ToolchainError("preview requires shared semantic modules")
    rows = []

    def compare(sources):
        pending = deque()

        def take():
            source, task = pending.popleft()
            result, counters = task.result() if pool else task
            stats.update(counters)
            code, record, query, witness, locations, restored = result
            rows.append(record)
            return Comparison(source, code, Evidence(record, query, witness=witness), locations, restored)

        for source in sources:
            args = path, versions, source, options
            task = pool.submit(_run, *args) if pool else _run(*args, store)
            pending.append((source, task))
            if len(pending) >= 3 * jobs:
                yield take()
        while pending:
            yield take()

    def diff(item, make):
        entry = key(versions, digest(Path(__file__).with_name("viewer_diff.py").read_bytes()),
                    item.evidence.record, item.locations)
        hit = store.read("diff", entry)
        if hit:
            stats["diff_hits"] += 1
            return hit
        payload = make()
        if item.evidence.record["status"] in SUCCESS:
            store.write("diff", entry, payload)
        return payload

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        root = Path(temp) / "library"
        index = _prepared(store, versions, semantic, selected, root)
        originals, groups, sources, laws = prepare_viewer(corpus, root, records, index)
        _publish(corpus, root, originals, groups, compare(sources), laws, diff, semantic)
        publish_new(root, destination)
    return rows


class LivePreview:
    """A local redirect plus immutable snapshots, usable directly through file://."""

    def __init__(self, path, corpus):
        self.root = path.resolve()
        if self.root.is_relative_to(corpus.resolve()) or path.is_symlink():
            raise ToolchainError("preview must be outside the corpus")
        self.root.mkdir(parents=True, exist_ok=False)
        self.number = 0
        self.page = self.root / "index.html"
        self.page.write_text(
            '<!doctype html><meta charset="utf-8"><title>Shader preview</title>'
            '<p>Waiting for the first shader check…</p>'
            '<script>function latest(id){location.replace(id+"/index.html"+location.hash)}</script>'
            '<script src="latest.js"></script><meta http-equiv="refresh" content="2">',
            encoding="utf-8",
        )

    def next(self):
        self.number += 1
        return self.root / str(self.number)

    def publish(self, folder):
        # A revision becomes visible only after its complete viewer exists.
        with (folder / "index.html").open("a", encoding="utf-8") as file:
            file.write("""
<script>
function latest(id) {
  if (id > CURRENT) location.replace("../" + id + "/index.html" + location.hash);
}
setInterval(() => {
  const script = document.createElement("script");
  script.src = "../latest.js?t=" + Date.now();
  script.onload = script.onerror = () => script.remove();
  document.head.append(script);
}, 1000);
</script>
""".replace("CURRENT", str(self.number)))
        current = self.root / "latest.js"
        staged = self.root / f"{self.number}.tmp"
        with staged.open("x", encoding="utf-8") as file:
            file.write(f"latest({self.number});\n")
        staged.replace(current)
