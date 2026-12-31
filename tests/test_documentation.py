"""Catch broken local links and stale command lines without running a shader."""

import re
import shlex
from pathlib import Path

import pytest

from shader_toolchain.cli import build_parser


ROOT = Path(__file__).resolve().parents[1]
GUIDES = [ROOT / "README.md", ROOT / "WORKFLOW.md", *sorted((ROOT / "docs").glob("*.md"))]


def heading_ids(text):
    # The guides use plain, unique headings. GitHub drops punctuation in fragments.
    for title in re.findall(r"^#+ (.+)$", text, re.MULTILINE):
        yield re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")


@pytest.mark.parametrize("guide", GUIDES, ids=lambda path: path.name)
def test_local_links(guide):
    text = guide.read_text(encoding="utf-8")
    for link in re.findall(r"\]\((?![a-z]+:)([^\s)]+)\)", text):
        relative, _, fragment = link.partition("#")
        target = (guide.parent / relative).resolve() if relative else guide
        assert target.exists(), link
        if fragment and target.suffix == ".md":
            assert fragment in heading_ids(target.read_text(encoding="utf-8")), link


def test_powershell_examples_parse():
    parser = build_parser()
    for guide in GUIDES:
        text = guide.read_text(encoding="utf-8")
        for block in re.findall(r"^```powershell\n(.*?)^```", text, re.MULTILINE | re.DOTALL):
            for line in re.sub(r"`\n\s*", " ", block).splitlines():
                match = re.match(r"uv run (?:--extra cvc5 )?sm-shaders (.+)", line)
                if match:
                    try:
                        parser.parse_args(shlex.split(match[1], posix=False))
                    except SystemExit as error:
                        if error.code:
                            pytest.fail(f"{guide.name} failed to parse {line!r} (exit {error.code})")
