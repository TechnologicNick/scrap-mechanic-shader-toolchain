import pytest

from shader_toolchain.recipes.common import emit_validated_module, semantic_worker_count
from shader_toolchain.sbc import D3DCompiler


def test_semantic_worker_count_defaults_to_logical_cpus(monkeypatch) -> None:
    monkeypatch.delenv("SM_SHADERS_JOBS", raising=False)
    monkeypatch.setattr("shader_toolchain.recipes.common.os.cpu_count", lambda: 12)

    assert semantic_worker_count(20) == 12
    assert semantic_worker_count(4) == 4


def test_semantic_worker_count_honors_environment(monkeypatch) -> None:
    monkeypatch.setenv("SM_SHADERS_JOBS", "3")
    assert semantic_worker_count(20) == 3


@pytest.mark.parametrize("value", ["0", "-1", "many"])
def test_semantic_worker_count_rejects_invalid_environment(
    monkeypatch, value: str
) -> None:
    monkeypatch.setenv("SM_SHADERS_JOBS", value)
    with pytest.raises(RuntimeError, match="SM_SHADERS_JOBS"):
        semantic_worker_count(20)


@pytest.mark.parametrize(
    ("stage", "profile", "semantic", "lane"),
    [
        ("vertex", "vs_5_0", "SV_Position", "SV_POSITION0.y"),
        ("pixel", "ps_5_0", "SV_Target0", "SV_TARGET0.y"),
    ],
)
def test_default_recipe_validation_rejects_same_abi_changed_math(
    tmp_path, stage, profile, semantic, lane
):
    compiler = D3DCompiler()
    body = f"float4 main() : {semantic} {{ return float4(1, 2, 3, 4); }}"
    shader = {
        "selector": "SM_SHADER_1234567890ABCDEF", "stage": stage, "entry_point": "main",
        "bundle_index": 0, "defines": [],
    }
    original = compiler.compile(body, "main", profile)
    with pytest.raises(RuntimeError, match=f"changed output traces: {lane}"):
        emit_validated_module(
            tmp_path, [shader], [original], compiler, recipe_name="test",
            shared_source=body.replace("1, 2", "1, 3"),
        )


def test_compute_recipe_traces_memory_effects_before_publishing_metadata(tmp_path):
    source = """
RWStructuredBuffer<uint> bins : register(u1);
[numthreads(8, 1, 1)]
void mainCS(uint3 id : SV_DispatchThreadID) {
    InterlockedAdd(bins[id.x], 1);
}
"""
    compiler = D3DCompiler()
    original = compiler.compile(source, "mainCS", "cs_5_0")
    record = {
        "selector": "SM_SHADER_1234567890ABCDEF", "stage": "compute", "entry_point": "mainCS",
        "bundle_index": 0, "defines": ["COMPUTE_SHADER"],
    }
    with pytest.raises(RuntimeError, match="changed output traces: u1"):
        emit_validated_module(
            tmp_path, [record], [original], compiler, recipe_name="scatter",
            shared_source=source.replace("id.x", "id.y"),
        )
    assert "semantic_recipe" not in record
    emit_validated_module(
        tmp_path, [record], [original], compiler, recipe_name="scatter", shared_source=source,
    )
    assert record["semantic_traced_outputs"] == 2  # Dispatch group and u1
    assert record["semantic_traced_loops"] == 0
