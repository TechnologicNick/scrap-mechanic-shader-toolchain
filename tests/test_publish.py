from pathlib import Path

import pytest

from shader_toolchain.publish import publish_new
from shader_toolchain.reconstruct import ToolchainError


@pytest.mark.parametrize("collision", [True, False])
def test_retry_a_brief_windows_lock_and_recheck_destination(tmp_path, monkeypatch, collision):
    dest, stage = tmp_path / "output", tmp_path / "stage"
    stage.write_text("export")
    rename = Path.rename
    waits = []

    def locked(path, target):
        if not waits:
            if collision:
                target.write_text("other file")
            error = PermissionError("locked")
            error.winerror = 32
            raise error
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", locked)
    monkeypatch.setattr("shader_toolchain.publish.time.sleep", waits.append)
    if collision:
        with pytest.raises(ToolchainError, match="already exists"):
            publish_new(stage, dest)
        assert stage.read_text() == "export"
        assert dest.read_text() == "other file"
    else:
        publish_new(stage, dest)
        assert dest.read_text() == "export"
    assert len(waits) == 1
