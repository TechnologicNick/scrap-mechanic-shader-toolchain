import pytest

from shader_toolchain.cli import build_parser


@pytest.mark.parametrize("command", [
    ["check", "main_part"],
    ["materialize", "output", "main_part", "--list"],
    ["prove", "output"],
    ["replay", "evidence"],
    ["probe-glass", "output"],
    ["gpu-fuzz", "output", "--shader", "main_part"],
])
def test_selectors_accept_viewer_ids_and_manifest_names(command):
    parser = build_parser()
    full = "SM_SHADER_9DDDCDCF5761B059"
    for selector in ("9dddcdcf5761b059", full):
        assert parser.parse_args([*command, "--selector", selector]).selector == full


def test_short_viewer_label_is_not_a_unique_key(capsys):
    with pytest.raises(SystemExit):
        build_parser().parse_args(["check", "--selector", "9DDDCDCF"])
    assert "16-digit hex ID" in capsys.readouterr().err
