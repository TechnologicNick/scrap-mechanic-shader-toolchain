from pathlib import Path

import pytest

from shader_toolchain import dxbc, dxbc_writer
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler


def test_missing_writer_has_an_actionable_diagnostic(tmp_path, monkeypatch):
    monkeypatch.setenv("SM_VKD3D_SHADER", str(tmp_path / "absent.dll"))
    with pytest.raises(ToolchainError, match="get-dxbc-writer"):
        dxbc_writer._library.__wrapped__()


def test_writer_keeps_every_chunk_and_offset():
    import os

    if not os.environ.get("SM_VKD3D_SHADER") and not Path("build/vkd3d/libvkd3d-shader-1.dll").exists():
        pytest.skip("optional vkd3d-shader library unavailable")
    for profile, source in (
        ("ps_5_0", "float4 main(float4 c:COLOR):SV_Target {return c * c.a;}"),
        ("cs_5_0", "[numthreads(1,1,1)] void main() {}"),
        ("vs_5_0", "float4 main(float4 p:POSITION):SV_Position {return p;}"),
    ):
        binary = D3DCompiler().compile(source, "main", profile)
        blocks = dxbc.parse(binary).chunks
        assert dxbc_writer.serialize(blocks) == binary
        reversed_items = list(reversed(blocks.items()))
        encoded = dxbc_writer.serialize(dict(reversed_items))
        assert list(dxbc.parse(encoded).chunks.items()) == reversed_items
