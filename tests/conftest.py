"""Build a routed feature module with synthetic bindings, without a game install."""

import pytest

from shader_toolchain.hlsl import FEATURE_MARKER, load_semantic_variants, render_factored_module
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.fullscreen import selector_wrappers


@pytest.fixture(scope="module")
def factored_pixels(tmp_path_factory: pytest.TempPathFactory):
    def build(name, flags_list, helpers, bindings, count):
        staging = tmp_path_factory.mktemp(name)
        root = staging / "semantic"
        module = root / "example.hlsl"
        definitions = {f"SM_SHADER_{i:016X}": flags for i, flags in enumerate(flags_list)}
        assert len(definitions) == count
        assert len({tuple(flags) for flags in definitions.values()}) == count
        header = [FEATURE_MARKER, "// SM_ENTRY_POINTS mainPS", '#include "include/inputs.hlsl"']
        header.extend(f'#include "include/{helper}.hlsl"' for helper in helpers)
        wrappers = selector_wrappers(
            staging, "example", definitions, header, asset(f"{name}_pixel.hlsl")
        )
        (root / "include/inputs.hlsl").write_text(bindings)
        for helper in helpers:
            (root / f"include/{helper}.hlsl").write_text(asset(helper + ".hlsl"))
        module.write_text(render_factored_module("example", [
            {"selector": key, "stage": "pixel", "entry_point": "mainPS", "defines": flags,
             "hlsl": wrappers[key]} for key, flags in definitions.items()
        ]))
        for key in definitions:
            path = root / f"include/example/{key}.hlsl"
            assert path.stat().st_size < 5000
            assert "#if" not in path.read_text()
        sources = load_semantic_variants(module, root, definitions)
        return {frozenset(flags): sources[key] for key, flags in definitions.items()}

    return build
