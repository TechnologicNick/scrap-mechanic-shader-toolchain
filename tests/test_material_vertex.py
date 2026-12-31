import math
import re

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.features import specialize_features
from shader_toolchain.material_fixture import material_execution
from shader_toolchain.proof.solver import verify_bytecodes
from shader_toolchain.recipes.common import asset
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.slice_hlsl import slice_entry_point


def part_vertex(*flags: str) -> str:
    source = """
// SM_ENTRY_POINTS mainVS
// SM_SPECIALIZE_HELPERS 2
// SM_BINDINGS_BEGIN
cbuffer Camera : register(b5)
{
    float4x4 cb_xViewToProjection;
    float4x4 worldToView;
}
cbuffer Frame : register(b12) { float3 cb_vShake; }
cbuffer Parents : register(b7) { float4x4 transformArray[1024]; }
cbuffer Bones : register(b4) { float4x4 xBones[128]; }
// SM_BINDINGS_END
"""
    for name in ("material_varyings", "material_paint", "material_vertex", "main_part_vertex"):
        source += asset(name + ".hlsl") + "\n"
    return specialize_features(source, {"test": ["VERTEX_SHADER", *flags]})["test"]


def test_full_placement_keeps_paint_and_shake_in_distinct_lanes() -> None:
    source = part_vertex("VS_FULL_TRANSFORM", "TRANSFER_COLOR")
    assert "LTWPACKED" not in source and "SkinVertex" not in source
    compiler = D3DCompiler()
    code = compiler.compile(source, "mainVS", "vs_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    paint = graph.format(trace.outputs["VERTEXCOLOR0.x"], 8)
    clip = graph.format(trace.outputs["SV_POSITION0.x"], 12)
    assert "INSTANCE_DATA0.x" in paint and "INSTANCE_DATA0.y" not in paint
    assert "INSTANCE_DATA0.y" in clip and "INSTANCE_DATA0.x" not in clip
    assert "LTW0" in clip and "cb7[" not in clip


def test_unoptimized_grid_reuses_the_last_translation_component_without_parallax() -> None:
    source = part_vertex("VS_SKEL_ANIM", "VS_SKIP_OPTIMIZATION")
    source = source.replace("[1024]", "[8]").replace("[128]", "[8]")
    standalone = slice_entry_point(source, "mainVS")
    assert len(standalone) < len(source)
    compiler = D3DCompiler()

    def build(text: str) -> bytes:
        return compiler.compile(text, "mainVS", "vs_5_0", skip_optimization=True, release=True)

    code = build(standalone)
    assert code == build(source)
    # FXC transposes the parent transform for the three position dots. The
    # final add already wrote the twelfth component in its destination lane.
    ops = compiler.to_assembly(code).decode().splitlines()
    parent = max(i for i, line in enumerate(ops) if "cb7[" in line)
    position = ops.index("mov r0.xyz, v0.xyzx", parent)
    moves = ops[parent + 2:position]
    assert len(moves) == 11
    assert all(re.fullmatch(r"mov r\d+\.[xyzw], r\d+\.[xyzw]", line) for line in moves)


def test_skinned_grid_vertex_packs_uv_sets_and_preserves_the_tangent_frame() -> None:
    flags = [
        "VS_INPUT_TANGENTS", "VS_INPUT_UV1", "VS_SKEL_ANIM", "VS_SKIP_OPTIMIZATION",
        "TRANSFER_NORMAL", "TRANSFER_TANGENTS", "TRANSFER_UV0", "TRANSFER_UV1",
    ]
    source = part_vertex(*flags)
    code = D3DCompiler().compile_variant(
        source, {"entry_point": "mainVS", "stage": "vertex", "defines": flags}
    )
    abi = ShaderReflector().abi(code)
    outputs = {(row["semantic"], row["index"]): row["mask"] for row in abi["outputs"]}
    assert (outputs["UV", 0], outputs["UV", 1]) == (3, 12)
    for axis in ("TANGENT", "BITANGENT", "NORMAL"):
        assert outputs[axis, 0] == 7
    assert {row["bind_point"] for row in abi["constant_buffers"]} == {4, 5, 7, 12}


def test_skinned_normal_preserves_the_order_of_the_original_dot_products() -> None:
    flags = [
        "VS_INPUT_TANGENTS", "VS_SKEL_ANIM", "VS_SKIP_OPTIMIZATION", "TRANSFER_NORMAL", "TRANSFER_TANGENTS",
    ]
    text = part_vertex(*flags)
    # The unoptimized shader computes the cross product first and retains
    # its ZXY order for the later bone dots. Pairing both permutations is
    # significant because the partial sums can round differently.
    normal = "mul(bone, float4(normal, 0.0))"
    reference = "float3(" + ", ".join(
        f"dot(bone[{i}].zxyw, float4(normal.zxy, 0.0))" for i in range(3)
    ) + ")"
    assert text.count(normal) == 1
    compiler = D3DCompiler()

    def compile_vertex(dot: str) -> bytes:
        return compiler.compile_variant(
            text.replace(normal, dot), {"entry_point": "mainVS", "stage": "vertex", "defines": flags}
        )

    explicit = compile_vertex(reference)
    result = verify_bytecodes(explicit, compile_vertex(normal), ordered_only=True).record
    assert result["status"] in {"proved", "dxbc-exact", "program-exact"}
    wrong = compile_vertex(reference.replace("normal.zxy", "normal.xyz"))
    assert verify_bytecodes(explicit, wrong, ordered_only=True).record["status"] == "inconclusive"


def test_part_wave_and_bitangent_use_the_rest_normal_even_with_morphing() -> None:
    declarations = """
struct Wave { float fSpeed, fStrength; };
cbuffer Motion : register(b3) { float cb_fTime; Wave cb_wave; }
"""
    compiler = D3DCompiler()
    for wave in ("VS_WAVE", "VS_WAVE_NO_SCALE"):
        source = declarations + part_vertex(
            "VS_FULL_TRANSFORM", "VS_INPUT_TANGENTS", "VS_POSE_0_ANIM",
            "TRANSFER_NORMAL", "TRANSFER_TANGENTS", wave,
        )
        code = compiler.compile(source, "mainVS", "vs_5_0")
        graph = ValueGraph()
        trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())

        def inputs(output):
            pending, seen = [trace.outputs[output]], set()
            while pending:
                node = pending.pop()
                if node not in seen:
                    seen.add(node)
                    pending.extend(graph.values[node].operands)
            return {graph.values[i].operation for i in seen if not graph.values[i].operands}

        clip = inputs("SV_POSITION0.x")
        bitangent = inputs("BITANGENT0.x")
        assert {"NORMAL0.x", "POSITION1.x"} <= clip
        assert {"NORMAL0.x", "TANGENT0.y"} <= bitangent
        assert "NORMAL1.x" not in clip | bitangent
        assert "NORMAL1.x" in inputs("NORMAL0.x")


def test_part_occlusion_inverts_only_the_selected_channel() -> None:
    compiler = D3DCompiler()
    graph = ValueGraph()
    for channel, component in (("G", "y"), ("R", "x")):
        for invert in (False, True):
            source = part_vertex(
                "VS_INPUT_COLOR", "TRANSFER_OCCLUSION", f"VS_OCCLUSION_CHANNEL_{channel}",
                *(["VS_INVERT_OCCLUSION"] if invert else []),
            )
            blob = compiler.compile(source, "mainVS", "vs_5_0")
            trace = graph.trace(compiler.to_assembly(blob, hex_literals=True).decode())
            expected = graph.intern("COLOR0." + component)
            if invert:
                expected = graph.intern("add", graph.intern("0x3f800000"), graph.intern("neg", expected))
            assert trace.outputs["OCCLUSION0.x"] == expected


def test_asset_third_pose_uses_the_low_half_of_z_and_interleaved_attributes() -> None:
    source = "cbuffer Camera : register(b5) { float4x4 cb_xViewToProjection, worldToView; }\n"
    source += "\n".join(asset(name + ".hlsl") for name in (
        "material_varyings", "material_paint", "material_vertex", "main_asset_vertex",
    ))
    flags = [
        "VERTEX_SHADER", "SM_ASSET", "TRANSFER_NORMAL", "TRANSFER_VIEW_POSITION",
        "VS_POSE_0_ANIM", "VS_POSE_1_ANIM", "VS_POSE_2_ANIM",
    ]
    compiler = D3DCompiler()
    body = specialize_features(source, {"test": flags})["test"]
    blob = compiler.compile(body, "mainVS", "vs_5_0")
    abi = ShaderReflector().abi(blob, include_bindings=True)
    inputs = {(row["semantic"], row["index"]): row["register"] for row in abi["inputs"]}
    assert inputs["POSITION", 3] + 1 == inputs["NORMAL", 3] == inputs["LTW", 0] - 1
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(blob, hex_literals=True).decode())
    weight = graph.intern("and", graph.intern("INSTANCE_DATA0.z"), graph.intern("0x0000ffff"))
    for output, target in (("VIEW_POSITION0.x", "POSITION3.x"), ("NORMAL0.x", "NORMAL3.x")):
        pending = [trace.outputs[output]]
        live = set()
        while pending:
            node = pending.pop()
            if node not in live:
                live.add(node)
                pending.extend(graph.values[node].operands)
        assert weight in live and graph.intern(target) in live


def test_asset_push_and_per_vertex_contact_sample_the_map_at_distinct_positions() -> None:
    declarations = """
cbuffer CB_PROJECTION : register(b5) { float4x4 cb_xViewToProjection, worldToView; }
cbuffer CB_PERFRAME : register(b12) {
    float3 cb_vMainCameraWorldPosition;
    float2 cb_vPushMapPos, cb_vPushMapScale, cb_vWind;
    float cb_fPushMapDepth, cb_fPushMapZ, cb_fTime;
    uint cb_uPushMapSize;
}
Texture2D<float3> tPushMap : register(t5);
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in (
            "material_varyings", "material_paint", "material_noise", "material_push",
            "material_wind", "main_asset_vertex",
        )
    )
    flags = [
        "VERTEX_SHADER", "VS_INPUT_COLOR", "VS_WIND_BASE", "VS_WIND_SOFT",
        "VS_PUSH", "VS_PUSH_PER_VERTEX", "TRANSFER_NORMAL",
    ]
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "mainVS", "vs_5_0")
    execution = material_execution({"stage": "vertex", "defines": flags}, code)
    assert execution["texture_slots"] == [5]
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    loads = [v for v in graph.values if v.operation.startswith("ld:t5(")]
    assert len(loads) == 2 and loads[0].operands != loads[1].operands
    assert "NOR0.x" in graph.format(trace.outputs["NORMAL0.x"], 8)


def test_asset_dither_and_frame_uv_share_projection_at_distinct_resolutions() -> None:
    declarations = """
cbuffer Camera : register(b5) {
    float4x4 cb_xViewToProjection, worldToView;
    uint2 cb_vuViewportSize;
    float2 cb_vRenderScale;
}
"""
    source = declarations + asset("material_varyings.hlsl") + asset("main_asset_vertex.hlsl")
    flags = ["VERTEX_SHADER", "SM_ASSET", "TRANSFER_DITHER", "TRANSFER_SCREEN_UV"]
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "mainVS", "vs_5_0", release=True)
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    values = graph.values
    for axis, scale in (("x", "z"), ("y", "w")):
        frame = values[trace.outputs["SCREEN_UV0." + axis]]
        noise = values[trace.outputs["NOISE_UV0." + axis]]
        assert frame.operation == noise.operation == "mul"
        uv, render_scale = frame.operands
        pixels, tile = noise.operands
        assert values[uv].operation == "mad"
        assert values[render_scale].operation == "cb5[8]." + scale
        assert values[pixels].operation == "mul"
        assert values[pixels].operands[0] == uv
        assert graph.format(values[pixels].operands[1]) == f"utof(cb5[8].{axis})"
        assert values[tile].operation == "0x3c000000"  # 1/128


def test_block_grid_projects_uv_by_face_and_routes_paint_to_the_array_layer() -> None:
    declarations = """
cbuffer CB_PROJECTION : register(b5) { float4x4 cb_xViewToProjection, worldToView; }
cbuffer CB_TRANSFORMS : register(b7) { float4x4 transformArray[1024]; }
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in (
            "material_varyings", "material_paint", "material_vertex", "material_tint", "main_block_vertex",
        )
    )
    flags = [
        "VERTEX_SHADER", "SM_BLOCK", "TRANSFER_COLOR", "TRANSFER_NORMAL",
        "TRANSFER_UV0", "TRANSFER_TANGENTS", "VS_DEPTH_PUSH_BACKSIDE",
    ]
    compiler = D3DCompiler()
    body = specialize_features(source, {"test": flags})["test"]
    code = compiler.compile(body, "mainVS", "vs_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    assert "COLORNORMALTILING0.x" in graph.format(trace.outputs["UV0.z"], 6)
    assert "POSITION0.w" in graph.format(trace.outputs["UV0.x"], 8)
    assert "COLORNORMALTILING" not in graph.format(trace.outputs["NORMAL0.x"], 10)

    # Check every packed word. The block layer occupies the byte normally
    # used for red, so all three color components move up by one byte.
    rgb = "DecodeTint(vertex.paint).yzw"
    assert rgb in body
    reference = body.replace(rgb, "float3((vertex.paint >> uint3(8, 16, 24)) & 255u) / 255.0")
    expected = compiler.compile(reference, "mainVS", "vs_5_0")
    proof = verify_bytecodes(expected, code, ordered_only=True)
    assert proof.record["status"] in {"proved", "program-exact", "dxbc-exact"}

    swapped = compiler.compile(body.replace(rgb, "DecodeTint(vertex.paint).wzy"), "mainVS", "vs_5_0")
    assert verify_bytecodes(expected, swapped, ordered_only=True).record["status"] == "inconclusive"


def test_slant_tables_reconstruct_the_rounded_geometry_for_all_dimensions() -> None:
    source = asset("main_slant_vertex.hlsl")

    def table(name: str) -> list[float]:
        values = source.split(f"{name}[64] = {{")[1].split("};")[0]
        return [float(v) for v in re.findall(r"\d+\.\d+", values)]

    sine, stretch = table("sine"), table("stretch")
    assert (len(sine), len(stretch)) == (64, 128)
    for i, sin_theta in enumerate(sine):
        z, y = 1 + i // 8, 1 + i % 8
        length = math.hypot(y, z)
        assert sin_theta == round(y / length, 4)
        assert stretch[i * 2:i * 2 + 2] == [round(length / y, 4), round(length / z, 4)]


def slant_uv_helper() -> str:
    source = asset("main_slant_vertex.hlsl")
    return source[source.index("float2 SlantUv("):].split("#endif", 1)[0]


def test_slant_projection_writes_the_diagonal_directly_and_selects_each_side() -> None:
    source = slant_uv_helper() + """
float2 main(float3 p : POSITION, uint3 size : SIZE, uint face : INDICES) : UV {
    return SlantUv(p * float3(size), face, size);
}
"""
    compiler = D3DCompiler()
    code = compiler.compile(source, "main", "vs_5_0", release=True)
    lines = [line.strip() for line in compiler.to_assembly(code).decode().splitlines()]
    start = next(i for i, line in enumerate(lines) if line.startswith("uge "))
    projection = lines[start:lines.index("ret")]
    assert [op.split()[0] for op in projection] == [
        "uge", "if_nz", "mul", "mov", "else", "mov", "mul", "endif",
        "else", "ieq", "mov", "and", "mov", "movc", "movc", "mul", "movc", "endif",
    ]
    assert projection[2].startswith("mul o0.y, ")
    assert projection[3].startswith("mov o0.x, ")


def test_slant_projection_for_every_size_and_face() -> None:
    helper = slant_uv_helper()
    header = "float2 main(float3 p : POSITION, uint face : INDICES) : UV\n{\n"
    compiler = D3DCompiler()

    def compile_uv(body: str) -> bytes:
        # Isolate the helper from FXC's vector packing. The release validator
        # checks the optimized full shader separately against the game.
        return compiler.compile(body, "main", "vs_5_0", release=True, skip_optimization=True)

    # Leave all three position words and the face index unconstrained.
    for y in range(1, 9):
        for z in range(1, 9):
            ratio = math.hypot(y, z) / max(y, z)
            u, v = ("p.x", "p.y") if y >= z else ("-p.x", "p.z")
            reference = header + f"""
    if (face == 8) return float2({u}, {v} * {ratio:.4f});
    if (face == 0) return p.xy * float2(-1, 1);
    if (face == 1) return p.xz;
    if (face == 2) return -p.zy;
    if (face == 3) return float2(p.z, -p.y);
    return 0;
}}"""
            lifted = helper + header + f"return SlantUv(p, face, uint3(1, {y}, {z})); }}"
            proof = verify_bytecodes(compile_uv(reference), compile_uv(lifted), ordered_only=True)
            assert proof.record["status"] in {"proved", "program-exact", "dxbc-exact"}, (y, z)
