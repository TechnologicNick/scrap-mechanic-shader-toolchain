"""Build a shared feature module with synthetic bindings, without a game install."""

import pytest

from shader_toolchain.hlsl import (
    FEATURE_MARKER,
    SharedModule,
    load_semantic_variants,
    render_shared_module,
)
from shader_toolchain.recipes.fullscreen import pixel_source
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.specialize_calls import SPECIALIZE_MARKER


@pytest.fixture(scope="module")
def shared_pixels(tmp_path_factory: pytest.TempPathFactory):
    def build(name, flags_list, helpers, bindings, count):
        staging = tmp_path_factory.mktemp(name)
        root = staging / "semantic"
        module = root / f"{name}.hlsl"
        definitions = {f"SM_SHADER_{i:016X}": flags for i, flags in enumerate(flags_list)}
        assert len(definitions) == count
        assert len({tuple(flags) for flags in definitions.values()}) == count
        shared = render_shared_module(name, "\n".join([
            FEATURE_MARKER, "// SM_ENTRY_POINTS mainPS", SPECIALIZE_MARKER,
            '#include "include/inputs.hlsl"', pixel_source(staging, helpers, name + "_pixel"),
        ]))
        module.write_text(shared)
        (root / "include/inputs.hlsl").write_text(bindings)
        assert shared.count(" mainPS(") == 1
        assert shared.count("#include") == len(helpers) + 1
        assert "SM_SHADER_" not in shared and not (root / "include" / name).exists()
        sources = load_semantic_variants(module, root, definitions)
        # A standalone consumer only needs the include tree and the original
        # defines. Exercise both ends of the feature matrix through FXC alone,
        # including the upscaler with no bound render targets.
        portable = SharedModule.read(root, name)
        compiler = D3DCompiler()
        examples = dict.fromkeys((
            next(iter(definitions)), next(reversed(definitions)),
            max(definitions, key=lambda k: len(definitions[k])),
        ))
        for key in examples:
            assert load_semantic_variants(module, root, definitions, selector=key) == {
                key: sources[key]
            }
            original = portable.compiler_source(definitions[key])
            assert compiler.compile(original, "mainPS", "ps_5_0") == compiler.compile(
                sources[key], "mainPS", "ps_5_0",
            ), definitions[key]
        return {frozenset(flags): sources[key] for key, flags in definitions.items()}

    return build
