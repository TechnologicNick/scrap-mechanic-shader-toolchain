"""Checks for the small offline landing page and its viewer links."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from shader_toolchain.cli import main
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.standings import write_standings


def library(path):
    (path / "_reader").mkdir(parents=True)
    (path / "_reader/catalog.js").write_text("loadShaderCatalog([]);")
    (path / "index.html").write_text("library")
    (path / "proofs.json").write_text("{}")
    return path


def test_standings_bind_relative_urls_without_copying_counts(tmp_path, monkeypatch, capsys):
    a = library(tmp_path / "build" / "project #1")
    b = library(tmp_path / "installed %")
    target = tmp_path / "build" / "standings"
    label = "Test </script><script>1</script>"
    monkeypatch.setattr(sys, "argv", [
        "sm-shaders", "standings", str(target), "--library", "Project", str(a),
        "--library", label, str(b),
    ])
    assert main() == 0
    index = target / "index.html"
    assert Path(capsys.readouterr().out.strip()) == index.resolve()
    text = index.read_text(encoding="utf-8")
    config = text.split("const libraries = ", 1)[1].split(";\n", 1)[0]
    assert json.loads(config) == [
        {"label": "Project", "url": "../project%20%231"},
        {"label": label, "url": "../../installed%20%25"},
    ]
    assert label not in text and "loadShaderCatalog([])" not in text
    assert text.count("</script>") == 1
    assert (a / "index.html").read_text() == (b / "index.html").read_text() == "library"
    with pytest.raises(ToolchainError, match="already exists"):
        write_standings(target, [("Project", a)])
    assert index.read_text(encoding="utf-8") == text


def test_invalid_library_is_never_published(tmp_path):
    a = library(tmp_path / "a")
    target = tmp_path / "out"
    for refs in ([], [("  ", a)], [("Project", a), (" project ", a)], [("Bad", a / "_reader")]):
        with pytest.raises(ToolchainError):
            write_standings(target, refs)
        assert not target.exists()


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_standings_agree_with_the_viewer_for_every_output_mode(tmp_path):
    a = library(tmp_path / "library")
    index = write_standings(tmp_path / "out", [("Project", a)])
    script = index.read_text(encoding="utf-8").split("<script>", 1)[1].split("</script>", 1)[0]
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader"
    source = (reader / "packing.js").read_text(encoding="utf-8")
    script = "const location = {hash:'',search:''};\n" + source + "\n" + script.split(
        "for (const {label} of libraries)", 1,
    )[0] + r"""
const assert = require("node:assert/strict");
const exact = {validation:"dxbc-exact", packed:{fxc:true, restored:true}};
const reordered = {validation:"program-exact", packed:{fxc:true, restored:true}};
const proof = {validation:"proved", packed:{fxc:false, restored:false}};
const restored = {validation:"conditional", restored:{status:"program-exact"},
  packed:{fxc:false, restored:true}};
assert.deepEqual(identityStats([exact, reordered], false),
  ["2 shaders", "2 identical programs", "2 byte-identical after packing"]);
assert.deepEqual(identityStats([exact, reordered, proof, restored], true),
  ["4 shaders", "3 identical programs", "3 byte-identical after packing"]);
assert.deepEqual(identityStats([exact, proof, {validation:"unknown"}], false),
  ["3 shaders", "1 identical program"]);
const statuses = ["dxbc-exact","program-exact","proved","conditional"];
for (const validation of [...statuses,"unknown","unsupported","inconclusive","compile-error"]) {
  for (const packed of [true,false]) for (const ordered of [true,false]) {
    const mode = outputMode(ordered, packed);
    for (const exact of [true,false]) {
      const row = {validation, packed:{fxc:exact,restored:!exact}};
      if (validation === "conditional") row.restored = {status:"proved"};
      if (validation !== "dxbc-exact" && validation !== "program-exact") row.packed.fxc = false;
      if (row.restored || !statuses.includes(validation) || validation === "proved") row.packed.restored = false;
      const expected = activeValidation(row,ordered,packed);
      assert.equal(category(row,mode), statuses.includes(expected) ? statuses.indexOf(expected) : 4);
    }
  }
}
"""
    subprocess.run(["node", "-"], input=script, text=True, encoding="utf-8", check=True)
