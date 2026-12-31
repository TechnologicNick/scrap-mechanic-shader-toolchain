"""Check whether shader fixtures detect mutations to specific code paths."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from shader_toolchain.coverage_probes import prepare_probes, run_probes
from shader_toolchain.reconstruct import ToolchainError, verify_output


# Mutate the specialized HLSL in memory. Selector IDs choose real permutations,
# and the unmodified shader has to pass first on the same adapter and seed.
WATER = "SM_SHADER_8ABE50753A1BB4A9"
GLASS = "SM_SHADER_B54EBA9AC12E4101"
REFRACTING_GLASS = "SM_SHADER_BBB9C071B5F3E290"
PART_PROBES = [
    ("third pose", "SM_SHADER_353C0AD07B4CB6C0",
     "(vertex.posePosition2 - vertex.position) * weights.z", "float3(0, 0, 0)"),
    ("skin weights", "SM_SHADER_1442067643B60FA6",
     "SkinVertex(float4(position, 1.0), bones, vertex.weights)", "position"),
    ("unoptimized bone weight", "SM_SHADER_2EEF435CC09AD998",
     "float weight = vertex.weights[i];", "float weight = 0.5 * vertex.weights[i];"),
    ("unoptimized normal order", "SM_SHADER_B65E79683C1D7DE4",
     "mul(bone, float4(normal, 0.0))", "mul(bone, float4(normal.zxy, 0.0))"),
    ("grid placement orientation", "SM_SHADER_17ADC700D0659794",
     "transpose(float4x3(right, forward, up, gridOrigin))",
     "transpose(float4x3(right, up, forward, gridOrigin))"),
    ("unoptimized animation frame", "SM_SHADER_E7A1C94CE6369F89",
     "(vertex.instance.w >> 16u) & 65535u", "vertex.instance.w & 65535u"),
    ("skinned occlusion channel", "SM_SHADER_9EED6A9F125F3369",
     "return color.r;", "return color.g;"),
    ("unoptimized picking channel", "SM_SHADER_08262D28BBB5D487",
     "uint channel = parent - group * 4;", "uint channel = (parent + 1u) & 3u;"),
    ("laser emission", "SM_SHADER_442F82453407E722",
     "result.color.rgb += LaserEmission(position);", "result.color.rgb += 0.0;"),
    ("paint accent", "SM_SHADER_9AD3A70320CF0DE5",
     "UnpackPaint(input.accentColor)", "UnpackPaint(0u)"),
    ("oriented detail", "SM_SHADER_A663DDD6F4F67D43",
     "rotated : detail", "detail : detail"),
    ("mesh decal handedness", "SM_SHADER_D0FC9B5C115FAD81",
     "sign(dot(reference, axis))", "-sign(dot(reference, axis))"),
    ("mesh decal albedo boost", "SM_SHADER_D0FC9B5C115FAD81",
     "1.0 + ags.r", "1.0 - ags.r"),
    ("laser refraction", "SM_SHADER_2808F11190796790",
     "uv += LaserRefraction(", "uv += 0.0 * LaserRefraction("),
    ("laser scan lines", "SM_SHADER_32B22E02282B52A3",
     "intensity += lines;", "intensity += 0.0;"),
    ("laser fog", "SM_SHADER_32B22E02282B52A3",
     "LaserFog(input.viewPosition) * cb_laser.fFogOpacity", "0.0"),
    ("light cone edge", "SM_SHADER_4607B3FFE1B327B0",
     "1.0 - edge * edge", "1.0 + edge * edge"),
    ("hologram base glow", "SM_SHADER_13E4FF37C41243F7",
     "saturate(pattern.b)", "saturate(pattern.b) + 0.4"),
    ("water reflection channels", "SM_SHADER_3C969C2544CB82AF",
     "float4(specular, gloss, 0.0, SURFACE_REFLECTION_TAG)", "float4(gloss, specular, 0.0, SURFACE_REFLECTION_TAG)"),
    ("glass reflection offset", "SM_SHADER_3D53DAEE22AE3847",
     "gloss += 1.0;", "gloss += 0.0;"),
    ("metal preview remap", "SM_SHADER_8B4D4D243F733D01",
     "response.gloss = metal.y;", "response.gloss = metal.x;"),
    ("dissolve edge glow", "SM_SHADER_0B8DE0A5BEBF4DFD",
     "lerp(edge.a, response.glow, fade)", "lerp(response.glow, edge.a, fade)"),
    ("foliage occlusion", "SM_SHADER_3EAEE21CE6AB9B1D",
     "response.occlusion = input.occlusion;", "response.occlusion = 1.0;"),
    ("ambient lights", WATER,
     "float3 color = (intensity * facing)", "float3 color = 16.0 + (intensity * facing)"),
    ("second light bit", WATER,
     "uint id = TakeClusterId(firstId, bits) - 256;",
     "uint id = TakeClusterId(firstId, bits) - 256; if (id == 1) additive += 16.0;"),
    ("second light word", WATER,
     "uint id = TakeClusterId(firstId, bits) - 256;",
     "uint id = TakeClusterId(firstId, bits) - 256; if (id == 32) additive += 16.0;"),
    ("spotlight cookie", "SM_SHADER_75EFC30A9116629D",
     "float2 uv = CookieUv(id, receiver.world);", "additive += 16.0; float2 uv = CookieUv(id, receiver.world);"),
    ("fallback probe", "SM_SHADER_F4792FD6AD16BC9F",
     "blend.fallback += color * weight;", "blend.fallback += (color + 8.0) * weight;"),
    ("local probe", "SM_SHADER_F4792FD6AD16BC9F",
     "blend.local += probe.rgb * contribution * valid;",
     "blend.local += (probe.rgb + 8.0) * contribution * valid;"),
    ("reflected view", "SM_SHADER_F4792FD6AD16BC9F",
     "float3 reflected = reflect(-view, normal);", "float3 reflected = reflect(view, normal);"),
    ("planar UV projection", "SM_SHADER_CDBB325A749CEF2D",
     "float2(dot(worldPosition, u), dot(worldPosition, v))", "float2(dot(worldPosition, v), dot(worldPosition, u))"),
    *[
        (f"glass cascade {layer}", GLASS,
         "float visibility = FilterCascade(coordinate, layer, cameraFade);",
         f"float visibility = layer == {layer} ? 0.0 : FilterCascade(coordinate, layer, cameraFade);")
        for layer in range(4)
    ],
    ("glass cascade transition", GLASS,
     "lerp(adjacent, visibility, blend)", "visibility"),
    ("glass cloud shadow", GLASS,
     "visibility - CloudShadow(world)", "visibility"),
    ("glass refraction", REFRACTING_GLASS,
     "uv += offset * saturate(separation * depth);", "uv += 0.0;"),
    ("glass depth blur", REFRACTING_GLASS,
     "saturate(cb_glass.fDepthBlurRcp * separation)", "0.0"),
    ("glass indirect light", GLASS,
     "reflection += IndirectLight(input.screen.xy)", "reflection += 0.0 * IndirectLight(input.screen.xy)"),
]

ICON = "SM_SHADER_AF4DBB990F9F4BC9"
CHARACTER_PROBES = [
    ("hologram scan speed", "SM_SHADER_4497F17459FD03FF",
     "frac(cb_fTime * 0.25)", "frac(cb_fTime * 0.5)"),
    ("skinned pose", "SM_SHADER_504CC0271B230977",
     "float blend = cb_vInstancePoseWeights.x;", "float blend = 0.0;"),
    ("frame handedness", "SM_SHADER_504CC0271B230977",
     "bool(packedTangent.w) ? 1.0 : -1.0", "bool(packedTangent.w) ? -1.0 : 1.0"),
    ("icon diffuse", ICON, "return float4(surface.albedo, alpha);", "return 0.0;"),
    ("icon normal", ICON, "return float4(MaterialNormal(input), alpha);", "return 0.0;"),
    ("icon lighting", ICON, "return float4(ShadePortrait(surface), alpha);", "return 0.0;"),
    ("portrait reflection", "SM_SHADER_18641CC646036C25",
     "lit += PreviewProbe(surface, view);", "lit -= PreviewProbe(surface, view);"),
    ("skin profile tag", "SM_SHADER_3934BE01075C47B9",
     "EncodeMaterialTag(MODEL_SKIN, profile)", "EncodeMaterialTag(MODEL_SKIN, profile ^ 1u)"),
    ("skin palette", "SM_SHADER_3934BE01075C47B9",
     "cb_profiles.arrSkin[vPaletteIndices.x].vSkinColor.rgb", "cb_profiles.arrSkin[0].vSkinColor.rgb"),
    ("subdermal light", "SM_SHADER_C949815EBCCAA5E1",
     "vSubdermalColor.rgb * skinThickness", "vSubdermalColor.rgb * 0.0"),
    ("hair gradient", "SM_SHADER_92F36897D01F79CF",
     "lerp(vGradientBegin.rgb, vGradientEnd.rgb, diffuse.r)", "vGradientBegin.rgb"),
]

TERRAIN_WATER = "SM_SHADER_3DD78D9327193683"
ASSET_PROBES = [
    ("editor fine grid", "SM_SHADER_F3F9811B8D853D25",
     "GridLines(world, 0.95, 0.98)", "GridLines(world, 0.1, 0.2)"),
    ("editor coarse grid", "SM_SHADER_F3F9811B8D853D25",
     "0.99, 0.994", "0.01, 0.02"),
    ("material cap vertical axis", "SM_SHADER_04D0669A5E254DFC",
     "float3(xy, diagonal.y, -view.y)", "float3(-xy, diagonal.y, -view.y)"),
    ("mesh decal blend", "SM_SHADER_4D51CC097859C804",
     "coverage = diffuse.a;", "coverage = diffuse.r;"),
    ("material scroll direction", "SM_SHADER_A8479F25A11B08F0",
     "uv - speed * phase", "uv + speed * phase"),
    ("translucent incidence", "SM_SHADER_63D6F0AFB425FACE",
     "float2(abs(dot(view, normal)), thickness)", "float2(0.0, thickness)"),
    ("translucent thickness", "SM_SHADER_C2B12351421371D6",
     "1.0 - saturate((separation + push) * translucent.fThicknessFactor)", "0.5"),
    ("parallax visibility", "SM_SHADER_85B6BB993DFF32EC",
     "visibility * pow(1.0 - thickness, 5.0)", "1.0"),
    ("blended material coverage", "SM_SHADER_E4198C9D2773D0D4",
     "float4(response, 0.0, surface.coverage)", "float4(response, 0.0, 0.0)"),
    ("water vertex height", "SM_SHADER_3A7DEE0A2AC1C99F",
     "height * (1.0 - near * near)", "0.0"),
    ("instance rotation", "SM_SHADER_2B8E7522C592C368",
     "world = rotated + origin;", "world = local + origin;"),
    ("per-vertex contact", "SM_SHADER_2B8E7522C592C368",
     "world += cross(-float3(bend, lift), normal);", "world += 0.0;"),
    ("foliage flutter", "SM_SHADER_2B8E7522C592C368",
     "float amplitude = (flutter * gust) * 650.0;", "float amplitude = 0.0;"),
    ("wind response on contact", "SM_SHADER_C83D727817553181",
     "weights *= windResponse;", "weights *= 1.0;"),
    ("dither at viewport resolution", "SM_SHADER_044BACA0F2B747AE",
     "float2(cb_vuViewportSize) * screen.xy", "screen.xy"),
    ("adaptive translation", "SM_SHADER_BCAD405828825A93",
     "origin.xy - origin.z * 0.5", "origin.xy"),
    ("asset fog distance", "SM_SHADER_70A6B58D3ABB060E",
     "distance = length(distance.xxx);", "distance = distance;"),
    ("impostor bake", "SM_SHADER_9309E4C85FA739A0",
     "uBakeColor == 1", "false"),
    ("impostor reflection channels", "SM_SHADER_2FE9E73ECC09ADDE",
     "float4(EncodeViewNormal(normal), response)", "float4(EncodeViewNormal(normal), response.yx)"),
    ("hair grain direction", "SM_SHADER_0F3347F45FB888A5",
     "float2(direction.y, -direction.x)", "float2(direction.y, direction.x)"),
    ("metal object tangent", "SM_SHADER_26BA5BAA49BE3C78",
     "normalize(input.objectTangent)", "normalize(input.objectTangent.yzx)"),
    ("metal response mapping", "SM_SHADER_A42DABC7ACAB0EF2",
     "response = RemapMetalResponse(response);", "response = RemapMetalResponse(response.yx);"),
    ("grunge additive color", "SM_SHADER_36174C9E67BAEA3B",
     "cb_grunge.vColor - albedo", "cb_grunge.vColor + albedo"),
    ("grunge vertex occlusion", "SM_SHADER_84F918988F07FC7C",
     "occlusion *= input.occlusion;", "occlusion *= 1.0;"),
    ("grunge gloss", "SM_SHADER_495DE6C0C6843A76",
     "lerp(response.y, cb_grunge.fGloss, mask)", "lerp(response.y, cb_grunge.fReflect, mask)"),
    ("grunge cutouts", "SM_SHADER_156ABD121B7ABF5D",
     "holes * cb_grunge.fOpacityLayer3", "0.0"),
    ("distance dither", "SM_SHADER_BF7E59DC91EA7010",
     "noise < input.dither", "false"),
    ("water caustics", TERRAIN_WATER,
     "WaterCaustics(worldBed.xy, height) * frame", "0.0"),
    ("caustic layer blend", TERRAIN_WATER,
     "CausticScale(layer + 1.0)", "CausticScale(layer)"),
    ("shoreline", TERRAIN_WATER, "foam * foamTint", "0.0 * foamTint"),
    ("distant glint", TERRAIN_WATER, "glint * palette.y", "0.0"),
    ("underwater refraction", "SM_SHADER_AD0796C7D2B7263F",
     "screen.z < refractedZ ? screen.xy : refracted", "screen.xy"),
    ("water behind glass", "SM_SHADER_03E7C2D68FD32A61",
     "color *= 0.5;", "color *= 1.0;"),
    ("opaque glass occlusion", "SM_SHADER_7DC340DC360A9F73",
     "surface.albedo *= occlusion;", "surface.albedo *= 0.0;"),
    ("glass light grid", "SM_SHADER_95B1938C3DDC4539",
     "viewDepth < cb_cluster.fClusterMaxFarTotal", "false"),
    ("tinted glass highlights", "SM_SHADER_12B8FFB052421FAC",
     "color += illumination * specular;", "color += 0.0;"),
]

BLOCK_PROBES = [
    ("block tint channels", "SM_SHADER_51885BC943347864",
     "DecodeTint(vertex.paint).yzw", "DecodeTint(vertex.paint).wzy"),
    ("block face", "SM_SHADER_E6300B9611D43052",
     "normals[face]", "normals[0]"),
    ("block corner", "SM_SHADER_E6300B9611D43052",
     "local.yz += v * offset.x;", "local.yz += v * offset.y;"),
    ("picking channel", "SM_SHADER_51ED6F2904B7B218",
     "cb_arrPickingId[group][channel]", "cb_arrPickingId[group][0]"),
    ("block array layer", "SM_SHADER_6A7D7FCBB8407036",
     "return input.uv.zzz;", "return 0.0;"),
]

SLANT_PROBES = [
    ("sloped edge", "SM_SHADER_4D053E19513F29EB",
     "float extension = border * cosTheta + border;", "float extension = border;"),
    ("slant stretch", "SM_SHADER_71699A318FA36807",
     "cell.y * scale.x", "cell.y"),
    ("slant side orientation", "SM_SHADER_71699A318FA36807",
     "if (face == 2) uv = -cell.zy;\n        if (face == 3) uv = float2(cell.z, -cell.y);",
     "if (face == 2) uv = float2(cell.z, -cell.y);\n        if (face == 3) uv = -cell.zy;"),
    ("slant tangent", "SM_SHADER_96E3074C8BD7C583",
     "size.y >= size.z ? -tangent : tangent", "tangent"),
    ("grid offset", "SM_SHADER_71699A318FA36807",
     "up), grid * 0.5", "up), grid * 0.25"),
]

CLUTTER_PROBES = [
    ("clutter seed", "SM_SHADER_5F200E8F75457415",
     "uint(vertex.terrain.w)", "0u"),
    ("terrain alignment", "SM_SHADER_AE23FC54A1BD6228",
     "offset = mul(slope, offset);", "offset = offset;"),
    ("clutter wind", "SM_SHADER_01CB882248BFA68E",
     "ClutterWind(origin.xy, local.z) * 0.12", "0.0"),
    ("clutter contact", "SM_SHADER_01CB882248BFA68E",
     "float3 anchor = origin + local;", "float3 anchor = origin;"),
    ("clutter contact height", "SM_SHADER_01CB882248BFA68E",
     "offset.z -= length(bend) * flexibility;", "offset.z -= 0.0;"),
    ("clutter depth dither", "SM_SHADER_902F37EB743765D4",
     "noise < min(0.7, input.fade)", "noise < 0.0"),
    ("clutter masked cap", "SM_SHADER_1365E48EA8711FCF",
     "cap.a * color.a", "cap.a"),
]

PROFILE_LIGHT = "SM_SHADER_0017B895232950AE"
FILTERED_LIGHT = "SM_SHADER_A70624A69E806B6C"
TEMPORAL_LIGHT = "SM_SHADER_B06A700AACA0FEEC"
LIGHT_PROBES = [
    ("light tile and depth slice", PROFILE_LIGHT,
     "cluster.header = sbVoxelLightIds[voxel * 33];", "cluster.header = sbVoxelLightIds[0];"),
    ("second point word", PROFILE_LIGHT,
     "uint id = TakeClusterId(firstId, bits) - 256;",
     "uint id = TakeClusterId(firstId, bits) - 256; if (id == 32) additive += 4.0;"),
    ("foliage transmission", PROFILE_LIGHT, " * 0.645 - 0.3", " * 0.0 - 0.3"),
    ("material model", PROFILE_LIGHT, "surface.model = MaterialModel(tag);", "surface.model = 0u;"),
    ("skin thickness", PROFILE_LIGHT, "transmission * cb_profiles.arrSkin[index].vSubdermalColor",
     "0.0 * cb_profiles.arrSkin[index].vSubdermalColor"),
    ("strand tangent", PROFILE_LIGHT, "HairLobe(surface, light, index)", "2.0"),
    ("translucent wrap", PROFILE_LIGHT,
     "response = light.intensity * response * 0.75;", "response = 8.0;"),
    ("metal anisotropy", PROFILE_LIGHT,
     "cb_profiles.arrMetal[index].vAnisotropy", "float2(8.0, 8.0)"),
    ("model seven", PROFILE_LIGHT,
     "AnisotropicLobe(surface, halfVector, axes, specular) *", "4.0 *"),
    ("low cascade filter", "SM_SHADER_F6D3B2B31DD0506D", " * (1.0 / 7.0)", " * 0.0"),
    ("spot near filter", FILTERED_LIGHT,
     "visibility = FilterShadowQuads(f, tap)", "visibility = 0.0 * FilterShadowQuads(f, tap)"),
    ("spot far filter", FILTERED_LIGHT,
     "visibility = tShadowAtlas.SampleCmpLevelZero(sShadowSamplerLinear, atlasUv, reference);",
     "visibility = 0.0;"),
    ("cookie animation", FILTERED_LIGHT, "cone *= lerp(first, second,", "cone *= 0.0 * lerp(first, second,"),
    ("screen shadow mask", TEMPORAL_LIGHT, "masks = tSSS.Load(surface.pixel);", "masks = 0.0;"),
    ("temporal shadow", TEMPORAL_LIGHT,
     "saturate(ao.y - CloudShadow(surface.worldPosition))", "saturate(0.0 - CloudShadow(surface.worldPosition))"),
    ("horizon light", FILTERED_LIGHT, "lighting = AddHorizonLight(surface, lighting);", ""),
    ("orthographic translation", "SM_SHADER_4F6D00B4C380182B", " + cb_vViewTranslate;", ";"),
]

LIT_PARTICLE = "SM_SHADER_4CFAC907FFFDED87"
BLENDED_PARTICLE = "SM_SHADER_C163D56E152BC62E"
PARTICLE_PROBES = [
    ("quad corner", LIT_PARTICLE, "pivot * 4 + vertex.vertexId", "pivot * 4"),
    ("ninth pivot", LIT_PARTICLE, "pivot * 4 + vertex.vertexId", "(pivot % 8) * 4 + vertex.vertexId"),
    ("quaternion", LIT_PARTICLE, "OrientedSprite(orientation, offset)", "float3(offset, 0)"),
    ("axial fade", LIT_PARTICLE, "tint * fade", "tint"),
    ("particle fog", LIT_PARTICLE, "output.tint.a *= 1.0 - fog.a;", "output.tint.a *= 0.0;"),
    ("sun shadows", LIT_PARTICLE, "0.65 * FilterCascade(shadow, 2, 0.0)", "0.0"),
    ("spot atlas", LIT_PARTICLE, "cone *= ParticleSpotVisibility(id, world);", "cone = 0.0;"),
    ("point illumination", LIT_PARTICLE,
     "cb_arrPoint[id].fIntensity * light.fade", "0.0"),
    ("soft intersection", BLENDED_PARTICLE, "if (separation < 0.0) discard;", "discard;"),
    ("particle cutoff", BLENDED_PARTICLE,
     "fade *= CutoffFade(texel.a, input.cutoff, cutoffLength, fadeByte, normalizedFade);", "fade *= 0.0;"),
    ("atlas normals", BLENDED_PARTICLE, "lighting *= ParticleLighting(", "lighting *= 0.0 * ParticleLighting("),
    ("mixed blend", BLENDED_PARTICLE, "lerp(additive, premultiplied, color.a)", "premultiplied"),
    ("masked glow", BLENDED_PARTICLE, "glow *= peak * peak;", "glow = 0.0;"),
    ("unlit override", BLENDED_PARTICLE, "output.color.rgb = color.rgb;", "output.color.rgb = 0.0;"),
]

TERRAIN_PARALLAX = "SM_SHADER_F43047DBE3117352"
TERRAIN_LOW = "SM_SHADER_B7B13462EC3A0ED3"
TERRAIN_PROBES = [
    ("LOD adjacency", "SM_SHADER_0079C8653E3B3140", "adjacent == sides", "false"),
    ("tessellated boundary", "SM_SHADER_C7E58FB5CB8E4A74", "sameLevel && adjacent", "false && adjacent"),
    ("surface to palette", "SM_SHADER_CE339D17B3856E1A",
     "weights[firstSlot]", "weights[0]"),
    ("sixth palette slot", TERRAIN_LOW, "weights[5] = input.extra.y;", "weights[5] = 0.0;"),
    ("strongest layers", TERRAIN_LOW, "weights[candidate] > selected[weakest]", "false"),
    ("wall corner", TERRAIN_LOW, "if (projection.w > 0.0)", "if (false)"),
    ("terrain grain direction", TERRAIN_LOW, "atan2(projection.y, projection.x)",
     "atan2(projection.x, projection.y)"),
    ("VP ramp", "SM_SHADER_A15444F54CDE4144", "lerp(diffuse, overlay.rgb, overlay.a)", "diffuse"),
    ("height ray", TERRAIN_PARALLAX, "pointOnRay -= delta;", "pointOnRay -= 0.0;"),
    ("grazing angle fade", TERRAIN_PARALLAX, "float t = 1.0 - abs(z);", "float t = 0.0;"),
    ("parallax refinement", TERRAIN_PARALLAX, "after / span : 0.5", "0.5 : 0.5"),
    ("distant surface", TERRAIN_PARALLAX, "if (p.distance < 100.0)", "if (true)"),
    ("height-only target", TERRAIN_PARALLAX, "result.displacement / result.coverage", "0.0"),
]

RIBBON = "SM_SHADER_1825BF7B15F10D28"
LINE_PROBES = [
    ("ribbon end", RIBBON, "output.along = -corner.y;", "output.along = corner.z;"),
    ("view-axis fallback", RIBBON, "cross(float3(0, 1, 0), along)",
     "cross(along, float3(0, 1, 0))"),
    ("endpoint reversal", RIBBON, "reverse[id] ? start : end", "end"),
    ("line depth fade", "SM_SHADER_1AC7E999F9D2D972",
     "float separation = lineDepth - sceneDepth;", "float separation = -12.0;"),
    ("line end opacity", "SM_SHADER_5771EA9F8DD0D86D",
     "fade * diffuse.a", "fade * 0.1"),
]

CLUTTER_BILLBOARD_PROBES = [
    ("quad top edge", "SM_SHADER_91655805A33D125E", "up * size.y", "up * 0.0"),
    ("noise tint", "SM_SHADER_91655805A33D125E", "ClutterTint(colorAndSlot, noise)",
     "ClutterTint(colorAndSlot, 0.0)"),
    ("packed layer", "SM_SHADER_39D285786583C800", "float3(input.uv, input.layer)",
     "float3(input.uv, 0.0)"),
    ("billboard cutout", "SM_SHADER_39D285786583C800", "diffuse.a < 0.2", "diffuse.a < 0.8"),
]

IMPOSTOR_VS = "SM_SHADER_43B7578C280BB86B"
IMPOSTOR_PS = "SM_SHADER_299E2F81B3F33374"
IMPOSTOR_PROBES = [
    ("azimuth correction", IMPOSTOR_VS, "yawAngle);", "0.0);"),
    ("latitude correction", IMPOSTOR_VS, "-(tilt * ringAngle)", "0.0"),
    ("upper pole", IMPOSTOR_VS, "clamp(adjacent, 0.0, 7.0)", "clamp(adjacent, 0.0, 6.0)"),
    ("polar axis", IMPOSTOR_VS, "vertex.view.y * -1.0", "vertex.view.y"),
    ("slot depth push", IMPOSTOR_VS, "vecImpostorSlots[slot].fPush", "0.0"),
    ("depth atlas", "SM_SHADER_874957EC6152B2B8", "ImpostorAtlasUv(corner.zw, view.tile)",
     "ImpostorAtlasUv(corner.zw, 0)"),
    ("dither fade", IMPOSTOR_PS, "paint.a < noise", "false"),
    ("tile selection", IMPOSTOR_PS, "ChooseTile(input, noise)", "input.tiles.x"),
    ("atlas column", IMPOSTOR_PS, "fmod(tile, tilesPerAxis)", "fmod(tile, 5.0)"),
    ("normal roll", IMPOSTOR_PS, "sincos(input.rotation, s, c);", "s = 0.0; c = 1.0;"),
    ("depth coverage", "SM_SHADER_BFABA15FD06DD28E",
     "coverage.x + coverage.y < 0.5", "coverage.x + coverage.y < 1.0"),
]

SURFACE_VS = "SM_SHADER_93E9EB7CF868DF6A"
SURFACE_PS = "SM_SHADER_271DE56511187988"
SURFACE_PROBES = [
    ("second ground tile", SURFACE_VS, "output.tile = tile;", "output.tile = 0;"),
    ("edge slope", SURFACE_VS, "edge ? slopes.zw : slopes.xy", "slopes.xy"),
    ("stitched height", "SM_SHADER_CB51223160E99D5F", "edge ? heights.y : heights.x", "heights.x"),
    ("unpainted ground", SURFACE_PS, "ReadLayer(input.worldUv, 8)", "ReadLayer(input.worldUv, 0)"),
    ("eighth paint", SURFACE_PS, "weights[channel + 4] = b[channel];",
     "weights[channel + 4] = channel == 3 ? 0.0 : b[channel];"),
    ("paint order", SURFACE_PS, "OrderByLayer(layers.weight.yz, layers.index.yz);", ""),
    ("paint weight association", SURFACE_PS, "weight = weight.yx;", "weight = weight.xy;"),
    ("paint coverage", SURFACE_PS, "(weight * paint.diffuse.a) * 2.0", "weight"),
]

EDITOR_SURFACE_PROBES = [
    ("editor UV scale", "SM_SHADER_59DCC1700088A71F", "grid * cb_info.fUvScale", "grid"),
    ("editor grid width", "SM_SHADER_A47C5852AF9A6586", "id / cb_info.uWidth", "id / 4"),
    ("editor paint map", "SM_SHADER_A34C804085865210", "tMatB.Sample(", "tMatA.Sample("),
]

TEXT_PROBES = [
    ("glyph placement", "SM_SHADER_E2960CDAFAF331A1", "glyph + offset", "glyph - offset"),
    ("clip-space snapping", "SM_SHADER_82BD1412A6AE9BB1",
     "floor(displaced / pixelSize)", "ceil(displaced / pixelSize)"),
    ("font normal", "SM_SHADER_DB56ED47C50C8B53",
     "normalize(input.normal)", "normalize(-input.normal)"),
    ("text overlay fade", "SM_SHADER_A3F92C6D5EB0A993",
     "alpha *= cb_overlay.fAlpha;", "alpha *= 0.01;"),
]

BILLBOARD_PROBES = [
    ("camera-facing basis", "SM_SHADER_E927E1D357786C38",
     "cross(toCamera, right)", "cross(right, toCamera)"),
    ("billboard depth bias", "SM_SHADER_3FA6AF73692DE931",
     "shiftedPosition.z +=", "shiftedPosition.z -="),
    ("instanced billboard center", "SM_SHADER_F6D8A7A0857900C7",
     "transformArray[transformIndex]", "transformArray[0]"),
    ("alpha mask", "SM_SHADER_97D4DC58FEFEF011", "alphaMask < 0.5", "alphaMask < 0.9"),
    ("tinted background", "SM_SHADER_5B638E4AD05F9101",
     "background *= color.rgb;", "background *= 0.0;"),
    ("solid cutoff", "SM_SHADER_046790B359B44E1F", "color.a < 0.5", "color.a < 0.75"),
    ("billboard tint", "SM_SHADER_5B638E4AD05F9101",
     "DecodeTint(input.packedColor)", "DecodeTint(input.packedColor).wzyx"),
]

DEBUG_DRAWER_PROBES = [
    ("debug mesh transform", "SM_SHADER_367A9B8344376965",
     "mul(localToWorld, worldPosition)", "position"),
    ("depth stripes", "SM_SHADER_DCAA02A4D7DA3793", "450.0 *", "360.0 *"),
    ("debug visibility", "SM_SHADER_BA95F986B729F96C", "visibility * 0.6", "visibility * 0.2"),
]

DECALS_PROBES = [
    ("projected volume", "SM_SHADER_28E784F5A9C136EB",
     "mul(cb_xViewToProjection, float4(viewPosition, position.w))", "mul(float4(viewPosition, position.w), cb_xViewToProjection)"),
    ("decal offset", "SM_SHADER_28E784F5A9C136EB", "instanceId + cb_uDecalOffset", "instanceId"),
    ("discard-only box", "SM_SHADER_A20E3ED55515AD92",
     "clip(0.5 - abs(local))", "clip(0.1 - abs(local))"),
    ("orthographic projection", "SM_SHADER_EBE65677510D9F5E",
     "corner + cb_vViewTranslate", "corner * distance"),
    ("atlas gradient", "SM_SHADER_5454FC9CDB594133", "* 2048.0", "* 16.0"),
    ("atlas layer", "SM_SHADER_5454FC9CDB594133", "float3(atlasUv, layers.x)", "float3(atlasUv, 0)"),
    ("tint byte order", "SM_SHADER_5454FC9CDB594133", "DecodeTint(layers.w)", "DecodeTint(layers.w).wzyx"),
    ("normal frame", "SM_SHADER_D120B3A627A7FCF0", "cross(dy, normal)", "cross(normal, dy)"),
    ("sparse material lanes", "SM_SHADER_1527231A78F79531", "ags.zy * ags.x", "ags.yz * ags.x"),
    ("diffuse occlusion", "SM_SHADER_F7848A360D00246D",
     "output.diffuse.rgb *= ags.x", "output.diffuse.rgb *= 1.0"),
]

COPY_LUT_BRIGHTNESS_PROBES = [
    ("second color grade", "SM_SHADER_FC801964ABE2F332",
     "secondGrade, cb_fLutBlend", "secondGrade, 0.0"),
    ("red fringe", "SM_SHADER_FC801964ABE2F332",
     "BarrelOffset(centered + fringe)", "BarrelOffset(centered)"),
    ("film grain", "SM_SHADER_FDA10003B6E4E573", "color += FilmGrain(unscaledUv);", "color += 0.0;"),
    ("vignette", "SM_SHADER_FC801964ABE2F332", "mad(Vignette(unscaledUv)", "mad(0.0"),
    ("screen tint", "SM_SHADER_FC801964ABE2F332", "lerp(color, cb_vScreenColor,", "lerp(color, 1.0,"),
    ("letterbox", "SM_SHADER_FDA10003B6E4E573", "unscaledUv.y < cb_fBlackBar", "unscaledUv.y < 0.0"),
    ("barrel distortion", "SM_SHADER_FC801964ABE2F332",
     "mad(cb_fBarrelDistortionIntensity,", "mad(0.0,"),
]

SSGI_DENOISE_PROBES = [
    ("far-plane early return", "SM_SHADER_FA893828706AFB4D",
     "centerDepth >= cb_vNearFarViewCorner.y", "centerDepth >= 10000.0"),
    ("neighbor rejection", "SM_SHADER_FA893828706AFB4D",
     "dot(accepted, 1.0) == 4.0", "dot(accepted, 1.0) >= 1.0"),
    ("screen shadow taps", "SM_SHADER_DC641C207993A11D",
     "shadowSum += tSSS.SampleLevel(", "shadowSum -= tSSS.SampleLevel("),
    ("depth coordinates", "SM_SHADER_FA893828706AFB4D",
     "unscaledUv * cb_settings.vRenderScale", "unscaledUv * 0.0"),
    ("material response", "SM_SHADER_FA893828706AFB4D",
     "(gloss * specular) * 3.6", "(gloss * specular) * 2.0"),
]

INDIRECT_TEMPORAL_PROBES = [
    ("view ray axes", "SM_SHADER_ECF18809F750B551",
     "float2(1.0, -1.0) + float2(0.0, 1.0)", "float2(-1.0, 1.0) + float2(1.0, 0.0)"),
    ("motion rejection", "SM_SHADER_ECF18809F750B551",
     "tolerance < displacement", "false"),
    ("volatile history", "SM_SHADER_ECF18809F750B551",
     "invalid ? 1.0", "invalid ? 0.0"),
    ("previous depth range", "SM_SHADER_96DFB334F4AB10F2",
     "cb_hdr.fPrevMaxDepth - 0.1", "cb_hdr.fMaxDepth - 0.1"),
    ("reprojected radiance", "SM_SHADER_96DFB334F4AB10F2",
     "lerp(moving, stationary, blend)", "stationary"),
    ("previous HDR", "SM_SHADER_558741279267933D",
     "return color / mad(luminance", "return color * mad(luminance"),
    ("far depth", "SM_SHADER_558741279267933D", "depth > 800.0", "depth > 1800.0"),
    ("depth mip", "SM_SHADER_96DFB334F4AB10F2",
     "const float depthMip = 1.0", "const float depthMip = 2.0"),
]

POST_SKY_PROBES = [
    ("world direction", "SM_SHADER_38D617AF987E1A1A",
     "mul((float3x3)viewToWorld, viewRay)", "mul(viewRay, (float3x3)viewToWorld)"),
    ("dither", "SM_SHADER_7A78793EBACBB8CB", "* 0.05 - 0.025", "* 0.0"),
    ("underwater sky", "SM_SHADER_38D617AF987E1A1A", "cameraSubmerged && raySubmerged", "false"),
    ("sun disc", "SM_SHADER_7A78793EBACBB8CB", "sun.disc + sun.glow", "sun.glow"),
]

POST_CLOUDS_PROBES = [
    ("cloud occlusion", "SM_SHADER_E7AA245934D8CD93", "!HasVisibleCloudPixel(uv)", "false"),
    ("history validity", "SM_SHADER_E7AA245934D8CD93", "tCache.GatherGreen", "tCache.GatherRed"),
    ("previous response", "SM_SHADER_E7AA245934D8CD93",
     "lerp(lighting.response, previous.x", "lerp(lighting.response, previous.y"),
    ("history confidence", "SM_SHADER_E7AA245934D8CD93",
     "previous.y + (hit.occupied", "previous.y - (hit.occupied"),
    ("detail noise", "SM_SHADER_E7AA245934D8CD93",
     "cloud -= weather * weather", "cloud += weather * weather"),
    ("low step density", "SM_SHADER_D1220AB3911ED6DA", "noise > boundary", "false"),
    ("high step density", "SM_SHADER_E7AA245934D8CD93", "noise > boundary", "false"),
    ("shell intersection", "SM_SHADER_D1220AB3911ED6DA",
     "projected - cb_clouds.fC", "projected + cb_clouds.fC"),
    ("cloud scattering", "SM_SHADER_D1220AB3911ED6DA",
     "float coverageSquared = coverage * coverage;", "float coverageSquared = 0.0;"),
]

POST_GODRAYS_PROBES = [
    ("underwater caustics", "SM_SHADER_B5529A979D0893D3",
     "return causticShape * distanceFade", "return distanceFade"),
    ("caustic mip level", "SM_SHADER_B5529A979D0893D3",
     "waterUv * firstScale, distanceBands.x", "waterUv * firstScale, 0.0"),
    ("shadow cascade", "SM_SHADER_5C0905CC81C73468",
     "base * cb_vCascadePixelSize, 1.0", "base * cb_vCascadePixelSize, 0.0"),
    ("shadow tap", "SM_SHADER_5C0905CC81C73468", "int2(-1, -1)", "int2(-1, 0)"),
    ("history blend", "SM_SHADER_5C0905CC81C73468", "historyWeight *= 0.8", "historyWeight *= 0.0"),
    ("ray step count", "SM_SHADER_B5529A979D0893D3",
     "GOD_RAY_STEP_COUNT = 42", "GOD_RAY_STEP_COUNT = 20"),
]

POST_COMPOSITION_PROBES = [
    ("probe reflection", "SM_SHADER_A90845D083D67373", "ProbeUv(reflected)", "ProbeUv(-reflected)"),
    ("reflection mip", "SM_SHADER_A90845D083D67373", "ProbeLodFromRoughness(surface.roughness)", "0.0"),
    ("profile mask", "SM_SHADER_02F5E4CBB117A82B", "surface.tag < WATER_REFLECTION_TAG", "surface.tag < 1.0"),
    ("orthographic camera", "SM_SHADER_9B59FB54A427A74F",
     "position.xy += cb_vViewTranslate", "position.xy *= depth"),
    ("water height", "SM_SHADER_F77E80661790CD86", "surface.world.z < height", "false"),
    ("caustic intensity", "SM_SHADER_F77E80661790CD86",
     "caustics * directLight * facing", "directLight * 0.0"),
    ("caustic UV", "SM_SHADER_C9D43E6AA1E137A9", "waterUv * secondScale", "waterUv * firstScale"),
    ("cascade occlusion", "SM_SHADER_B79B7C646D15CCA5", "model == MODEL_FOLIAGE", "model == MODEL_CLUTTER"),
    ("emissive fog", "SM_SHADER_2A022B2646350723", "glow * 0.35", "glow * 0.0"),
    ("depth history", "SM_SHADER_2A022B2646350723", "min(0.5, surface.glow * 0.5)", "0.0"),
]

POST_VOLUMETRIC_PROBES = [
    ("history reprojection", "SM_SHADER_9D5318B536BEEB75",
     "previousNdc * float2(0.5, -0.5)", "-previousNdc * float2(0.5, -0.5)"),
    ("rejected history", "SM_SHADER_74E3B84C4F3956F0",
     "(cameraWeight * depthWeight - error)", "(cameraWeight * depthWeight + error)"),
    ("tile selection", "SM_SHADER_9D5318B536BEEB75",
     "cb_cluster.vVoxelDims.xy * screenUv", "cb_cluster.vVoxelDims.xy * screenUv.yx"),
    ("sphere falloff", "SM_SHADER_74E3B84C4F3956F0", "cb_arrSphere[id].fRcpMaxRadius", "0.0"),
    ("second sphere group", "SM_SHADER_9D5318B536BEEB75", "header & 0xff;", "header & 0x01;"),
    ("second cone group", "SM_SHADER_74E3B84C4F3956F0", "header & 0xff00", "header & 0x0100"),
    ("cookie layer", "SM_SHADER_74E3B84C4F3956F0", "float3(uv, cookie)", "float3(uv, 0)"),
    ("cone shadow", "SM_SHADER_9D5318B536BEEB75", "fFade + visibility", "fFade + 1.0"),
    ("noise phase", "SM_SHADER_9D5318B536BEEB75", "cb_fTime * 20.0", "cb_fTime * 10.0"),
    ("step length", "SM_SHADER_74E3B84C4F3956F0", "quality * 0.6", "quality * 0.3"),
    ("HDR response", "SM_SHADER_9D5318B536BEEB75", "cb_hdr.fPow", "1.0"),
]

def indirect_shared_probes(selector: str):
    # Each helper is used on both sides of the half/full-resolution boundary.
    # Mutate it in isolation in a real consumer of each resolution.
    return [
        ("AO depth range", selector, "AO_DEPTH_RANGE = 499.9", "AO_DEPTH_RANGE = 49.9"),
        ("gloss response", selector, "pow(abs(roughness), 0.75)", "0.5"),
        ("camera stability", selector, "cameraMotion / tolerance", "1.0"),
        ("near history", selector, "saturate((depth - 0.8) * 4.0) * 0.2 + 0.8", "0.2"),
    ]


INDIRECT_CASCADE_UPSCALE_PROBES = [
    *indirect_shared_probes("SM_SHADER_AEDE88DF42CB8FB5"),
    ("cross radius", "SM_SHADER_921E3F4DAF84D21E", "CrossRadius(depth, filter.shininess, flatness)", "1"),
    ("center footprint", "SM_SHADER_E6D6654979A716B3",
     "int2(0, 0), int2(1, 0)", "int2(1, 0), int2(1, 0)"),
    ("depth threshold", "SM_SHADER_18B798E9FCFD592D", "threshold * threshold", "0.05"),
    ("Gaussian confidence", "SM_SHADER_1AF98530DEF6F16A",
     "lerp(gaussian, bias, filter.shininess)", "bias"),
    ("fallback coverage", "SM_SHADER_86FD526CC8FA3685", "tap.matches * 0.25 + 0.01", "0.01"),
    ("previous indirect", "SM_SHADER_DF549B4574180EC4",
     "history.stability != 0.0", "false"),
    ("history swizzle", "SM_SHADER_AEDE88DF42CB8FB5", "history[channels.y]", "history[channels.x]"),
    ("history rejection", "SM_SHADER_331EB24E19DFC722", "any(neighbors < 0.0)", "false"),
    ("filtered visibility", "SM_SHADER_C3A1DD1760F619CD",
     "FilterShadowSeven(taCascades", "0.0 * FilterShadowSeven(taCascades"),
    ("cascade transition", "SM_SHADER_FBD2A89973378F91",
     "blend = saturate(boundary / width)", "blend = 1.0"),
    ("device depth", "SM_SHADER_A32AC9C3165D5A0D",
     "(cb_xViewToProjection._m22 + deviceDepth)", "(cb_xViewToProjection._m22 + 1.0)"),
    ("orthographic camera", "SM_SHADER_82A38AB752D78705",
     "position.xy += cb_vViewTranslate", "position.xy *= depth"),
    ("sun transmission", "SM_SHADER_97AC5238AC557F4B", "transmission > 0.01", "false"),
    ("ambient darkening", "SM_SHADER_8DB800FDAF044353", "1.0 - contact", "0.0"),
    ("high history weight", "SM_SHADER_D9CED0CFB06036DC", "response = 0.65", "response = 0.25"),
    ("material response", "SM_SHADER_4FE7963822CE960E", "1.0 - material.y", "material.y"),
    ("far plane", "SM_SHADER_6A5AFFB8351560F5", "cb_vNearFarViewCorner.y - 1.0", "999.0"),
]

INDIRECT_LIGHT_PROBES = [
    *indirect_shared_probes("SM_SHADER_4BBC2E1DE2D126E1"),
    ("point shadow", "SM_SHADER_50F4E7C9B6AB67B7",
     "visibility[i] = TraceScreenShadow", "visibility[i] = 0.6 * TraceScreenShadow"),
    ("fourth point", "SM_SHADER_42264E462628CD0E",
     "visibility[i] = TraceScreenShadow", "visibility[i] = (i == 3 ? 0.6 : 1.0) * TraceScreenShadow"),
    ("cascade shadow", "SM_SHADER_BC99D8BB857660DE",
     "visibility.x = TraceScreenShadow", "visibility.x = 0.6 * TraceScreenShadow"),
    ("advance near hit", "SM_SHADER_14DEC489D94CD186", "stepDepth *= 0.85", "stepDepth *= 0.5"),
    ("advance behind", "SM_SHADER_14DEC489D94CD186", "stepDepth *= 1.2", "stepDepth *= 1.6"),
    ("rounded tag", "SM_SHADER_BC99D8BB857660DE", "models == MODEL_CLUTTER", "models == 3u"),
    ("low horizon", "SM_SHADER_C8226CAD251A2CEA",
     "search.stepSize * step", "search.stepSize * (step + 1)"),
    ("high horizon", "SM_SHADER_144A4DCC88EBE22A", "AO_STEPS = 3", "AO_STEPS = 2"),
    ("orthographic eye", "SM_SHADER_EEE21E1B28245674",
     "surface.position.xy += cb_vViewTranslate", "surface.position.xy -= cb_vViewTranslate"),
    ("local probe", "SM_SHADER_489C343A35C3540B",
     "probe.rgb * contribution", "probe.bgr * contribution"),
    ("fallback probe", "SM_SHADER_489C343A35C3540B",
     "blend.fallback += color * weight", "blend.fallback += color.bgr * weight"),
    ("metal tint", "SM_SHADER_489C343A35C3540B", "metal.rgb, metal.a", "metal.grb, metal.a"),
    ("irradiance", "SM_SHADER_6E26988F10B3B1AD", "gi.rgb + gi.rgb", "gi.zyx + gi.zyx"),
    ("probe AO", "SM_SHADER_E2F8A73FD9B8DD2E",
     "ao = taAo.SampleLevel", "ao = 0.3 * taAo.SampleLevel"),
    ("daylight", "SM_SHADER_17A15E48E345A178", "0.6, intensity", "0.1, intensity"),
    ("previous camera", "SM_SHADER_6499CBF6AC5FDE82",
     "cb_xPrevWorldToViewProjection, float4(world, 1.0)", "cb_xViewToProjection, float4(world, 0.5) + float4(1,1,1,1)"),
    ("negative volatility", "SM_SHADER_6499CBF6AC5FDE82",
     "if (history.volatility < 0.0)", "if (history.volatility > 0.0)"),
    ("hit cache", "SM_SHADER_6499CBF6AC5FDE82",
     "estimated, history.hitCache, blend", "estimated, history.hitCache, blend * 0.5"),
    ("trace reversal", "SM_SHADER_6499CBF6AC5FDE82", "? 1.0 : -0.5", "? 1.0 : 0.5"),
    ("paired radiance", "SM_SHADER_6499CBF6AC5FDE82", "b.color * weight.y", "b.color.bgr * weight.y"),
    ("SSR load", "SM_SHADER_6499CBF6AC5FDE82",
     "tSSR.Load(int3(pixel, search.mip))", "tSSR.Load(int3(pixel, search.mip)).bgr"),
    ("SSR sample", "SM_SHADER_1CC9D0B2BA61EB69",
     "tSSR.SampleLevel(LinearClampClamp, trace.lastUv, search.mip)", "tSSR.SampleLevel(LinearClampClamp, trace.lastUv, search.mip).bgr"),
    ("ultra gather", "SM_SHADER_7A72885A7E847814", "int2(mip, mip)", "int2(mip, 0)"),
    ("AO spread", "SM_SHADER_4BBC2E1DE2D126E1",
     "HorizonVisibility(surface, gi.spread)", "HorizonVisibility(surface, 1.0)"),
    ("AO ray occlusion", "SM_SHADER_86B8C39B962C270D",
     "trace.occlusion * (1.5 / 16.0)", "trace.occlusion * (0.5 / 16.0)"),
]

CMP_AUTO_HDR_PROBES = [
    ("stored target clamp", "SM_SHADER_C58B7A6208191842",
     "adaptedTarget = saturate(nextTarget)", "adaptedTarget = nextTarget"),
    ("unclamped adaptation", "SM_SHADER_C58B7A6208191842",
     "mad(nextTarget - current", "mad(adaptedTarget - current"),
    ("clear feedback", "SM_SHADER_DDCC64A5AF3D88DD",
     "sbHDRFeedback[index] = 0", "sbHDRFeedback[index] = 1"),
    ("indoor range", "SM_SHADER_970CCDEC14E6E2BF", "rcp(range - setting.fBase)", "rcp(range)"),
    ("depth quantization", "SM_SHADER_FBF6A9CDF3E23327",
     "ceil(measuredDepth * (1.0 / 150.0))", "floor(measuredDepth * (1.0 / 150.0))"),
    ("glow gate", "SM_SHADER_FBF6A9CDF3E23327", "return highGate * lowGate;", "return 0.0;"),
    ("color history", "SM_SHADER_C58B7A6208191842", "cb_hdr.vAvgColor,", "cb_hdr.vAvgColor.bgr,"),
]

CMP_UPDATE_REFLECTION_PROBES = [
    ("bounding box center", "SM_SHADER_E4960F68C4342561",
     "(bounds.vMin + bounds.vMax) * 0.5", "bounds.vMin"),
    ("minimum probe size", "SM_SHADER_E4960F68C4342561",
     "2.0, abs(clippedMax", "1.0, abs(clippedMax"),
    ("GI distance", "SM_SHADER_E4960F68C4342561",
     "LargestExtent(source.vExtents) >= 64.0", "LargestExtent(source.vExtents) >= 90.0"),
]

CMP_WATER_NORMAL_PROBES = [
    ("Sobel Y", "SM_SHADER_D46043AF6BAD6322", "(south - north) * 2.0", "(north - south) * 2.0"),
    ("wrapped X", "SM_SHADER_D46043AF6BAD6322",
     "(center.x + wrapMask) & wrapMask", "(center.x == 0 ? 0 : center.x - 1)"),
]

CMP_NORMAL_MIPS_PROBES = [
    ("fourth mip", "SM_SHADER_3BA70269294FC6FA",
     "ReduceShared(groupThreadId.xy, 4)", "ReduceShared(groupThreadId.xy, 2)"),
]

CMP_DEPTH_BOUNDS_PROBES = [
    ("nonzero axis", "SM_SHADER_E9AAC6C5CCE14B7B",
     "axis.y * viewPosition.y", "axis.y * viewPosition.x"),
    ("other direction", "SM_SHADER_B8AE9480BF6E5F6B", "axis.z, -viewDepth", "axis.z, viewDepth"),
    ("scan last column", "SM_SHADER_E4DDF9C4084B6C28", "x < 4", "x < 3"),
    ("ceiling", "SM_SHADER_1E8782AB0F92C988",
     "min(64.0, abs(worldAxis))", "min(40.0, abs(worldAxis))"),
    ("stage previous faces", "SM_SHADER_181D0405ADE60281",
     "- sbBounds[cb_index.uIndex].vMin", "+ sbBounds[cb_index.uIndex].vMin"),
    ("translated origin", "SM_SHADER_181D0405ADE60281",
     "origin + sbBounds", "float3(0,0,0) + sbBounds"),
    ("earlier face", "SM_SHADER_181D0405ADE60281",
     "sbBounds[cb_index.uIndex].vMax;", "sbBounds[0].vMax;"),
]

CMP_HZB_HDR_PROBES = [
    ("first depth", "SM_SHADER_4908E9B95158A6C5",
     "EncodeAoDepth(depth.x)", "EncodeAoDepth(reducedDepth)"),
    ("second reduction", "SM_SHADER_D9DEA4D0621AE507",
     "MaxDepth(thread.xy, 2)", "MaxDepth(thread.xy, 1)"),
    ("export", "SM_SHADER_68A941325041020F", "min(depth, exported)", "depth"),
    ("color history crop", "SM_SHADER_C54E0D6FA461FCC4",
     "min(pixel, cb_vuPrevMaxPixel)", "min(pixel, cb_vuMaxPixel)"),
    ("dark patches", "SM_SHADER_C54E0D6FA461FCC4", "1.0 / 3.0) <= 0.1", "1.0 / 3.0) <= 0.01"),
    ("bright patches", "SM_SHADER_C54E0D6FA461FCC4", "maximum >= 0.75", "maximum >= 1.0"),
    ("HDR depth", "SM_SHADER_315E4C847783661C", "0.25 / 800.0", "0.25 / 600.0"),
    ("spot mask", "SM_SHADER_BD29541C36A0A75E", "0x00ff0000u", "0x00010000u"),
    ("last spot", "SM_SHADER_E6C12AC8E77A6F23",
     "if (!spot.uEnabled)", "if (!spot.uEnabled || id == 254)"),
    ("disabled", "SM_SHADER_BD29541C36A0A75E",
     "if (!spot.uEnabled) return;", "if (spot.uEnabled == 2) return;"),
    ("out of range", "SM_SHADER_BD29541C36A0A75E",
     "distance * spot.fRcpRange <= 1.0", "distance * spot.fRcpRange <= 200.0"),
    ("cone cutoff", "SM_SHADER_E6C12AC8E77A6F23", "cone > 0.0", "cone >= 0.0"),
    ("shadow mip", "SM_SHADER_C54E5FB116E7A835", "4096.0;", "1024.0;"),
    ("two depths", "SM_SHADER_4D94960A680BD9F1",
     "ShadowFeedback(basePixel, depth.xz)", "ShadowFeedback(basePixel, depth.xy)"),
    ("spot distance", "SM_SHADER_602BC59B4859E30D", "(-1.0 / 256.0)", "(-1.0 / 128.0)"),
    ("shadow point count", "SM_SHADER_E6C12AC8E77A6F23", "9 + id * 3], 1", "9 + id * 3], 2"),
    ("cluster depth", "SM_SHADER_BD29541C36A0A75E", "float slice = depth *", "float slice = 0.0 *"),
    ("far limit", "SM_SHADER_E6C12AC8E77A6F23",
     "depth.x < cb_cluster.fClusterMaxFarLights", "depth.x < 0.5 * cb_cluster.fClusterMaxFarLights"),
    ("ortho shift", "SM_SHADER_4D94960A680BD9F1",
     "position.xy += cb_vViewTranslate", "position.xy -= cb_vViewTranslate"),
]

CMP_CLUSTER_CULLING_PROBES = [
    ("first slice", "SM_SHADER_FCD0FF9C6A52CD98",
     "if (ranges.y != 0)", "if (ranges.y != 0 && slice >= 2)"),
    ("second half", "SM_SHADER_FBCD0F204D841133", "odd ? pair.zw : pair.xy", "pair.xy"),
    ("ambient masks", "SM_SHADER_FCD0FF9C6A52CD98",
     "AddMaskBit(header, 0, ambientId);", "AddMaskBit(header, 0, ambientId & 254);"),
    ("point range", "SM_SHADER_FCD0FF9C6A52CD98",
     "cb_cluster.uAmbient + points.x", "cb_cluster.uAmbient"),
    ("per-family clear", "SM_SHADER_FBCD0F204D841133",
     "if (clearForNextFamily) familyMasks[word] = 0;", ""),
    ("last bit", "SM_SHADER_FCD0FF9C6A52CD98", "1u << (id & 31u)", "1u << (id & 30u)"),
    ("cone sphere", "SM_SHADER_FCD0FF9C6A52CD98",
     "float4 sphere = cb_arrCullData[record + 1];", "float4 sphere = cb_arrCullData[record];"),
    ("cone axis", "SM_SHADER_FBCD0F204D841133", "scale.y * projection", "scale.y * abs(projection)"),
    ("probe back plane", "SM_SHADER_FBCD0F204D841133", "-z.xyz, opposite.z", "-z.xyz, opposite.x"),
    ("probe mask", "SM_SHADER_FCD0FF9C6A52CD98",
     "AddMaskBit(header, 24, id);", "AddMaskBit(header, 24, 0);"),
    ("orthographic corner", "SM_SHADER_FBCD0F204D841133",
     "corners *= cb_cluster.vViewCorner.xyxy", "corners *= cb_cluster.vViewCorner.yxyx"),
    ("perspective near", "SM_SHADER_FCD0FF9C6A52CD98",
     "nearCorners = corners * depth.x", "nearCorners = corners * depth.y"),
    ("empty ranges", "SM_SHADER_FCD0FF9C6A52CD98",
     "uint header = 0;\n    if (ranges.y", "uint header = 1;\n    if (ranges.y"),
]

CMP_FFT_BUTTERFLY_SHARED_PROBES = [
    ("wave dispersion", "SM_SHADER_4CD242A532C34DE2", "cb_waterParams.fTime * sqrt", "0.5 * cb_waterParams.fTime * sqrt"),
    ("inverse butterfly", "SM_SHADER_4CD242A532C34DE2",
     "? current + RotateComplex", "? current - RotateComplex"),
    ("checkerboard", "SM_SHADER_0FE22C18369CEAEF", "? -1.0 : 1.0", "? 1.0 : -1.0"),
    ("column scale", "SM_SHADER_0FE22C18369CEAEF", "(1.0 / SIZE)", "(0.5 / SIZE)"),
]

CMP_WATER_INIT_SPECTRUM_PROBES = [
    ("wind direction", "SM_SHADER_562789B84F3EAF29",
     "waveDirection, cb_waterParams.vWindDirection", "waveDirection, cb_waterParams.vWindDirection.yx"),
    ("Gaussian phase", "SM_SHADER_562789B84F3EAF29",
     "float2(gaussianRadius * cosine, gaussianRadius * sine)",
     "float2(gaussianRadius * sine, gaussianRadius * cosine)"),
    ("second random number", "SM_SHADER_562789B84F3EAF29", "NextRandom(firstRandom)", "firstRandom"),
]

CMP_FSR_PROBES = [
    ("EASU channels", "SM_SHADER_B5AAB340D2283A68",
     "tOut[pixel] = float4(color, 1.0);", "tOut[pixel] = float4(color.bgr, 1.0);"),
    ("RCAS half", "SM_SHADER_CCB50F1969826607",
     "tOut[pixel] = float4(color, 1.0);", "tOut[pixel] = float4(color.bgr, 1.0);"),
]

CMP_CLUSTER_TO_VOLUMETRICS_PROBES = [
    ("incomplete slice", "SM_SHADER_D38867F9D72FEACA",
     "thread.x < cb_cluster.uClusterSliceSize", "thread.x <= cb_cluster.uClusterSliceSize"),
    ("point and spot bytes", "SM_SHADER_D38867F9D72FEACA",
     "recordOffset] >> 8", "recordOffset] >> 16"),
    ("union across slices", "SM_SHADER_D38867F9D72FEACA",
     "masks[word] |= sbVoxelLightIds", "masks[word] = sbVoxelLightIds"),
    ("skip inactive words", "SM_SHADER_D38867F9D72FEACA",
     "while (header != 0)", "header |= 1; while (header != 0)"),
]

POST_SMAA_PROBES = [
    ("edge predicate", "SM_SHADER_EF033546FAC651AD",
     "SMAA_PREDICATION_THRESHOLD 0.001", "SMAA_PREDICATION_THRESHOLD 0.125"),
    ("west and north edge taps", "SM_SHADER_3257C5FC1EF6710B",
     "{ offset0, offset1, offset2 }", "{ offset1, offset0, offset2 }"),
    ("search bound", "SM_SHADER_10626D253DFB1C19", "coord.x > end &&", "coord.x > end + 0.09 &&"),
    ("diagonal edge chains", "SM_SHADER_85870AA5B109AF0E",
     "weights.rg = SMAACalculateDiagWeights", "weights.rg = 0.5 * SMAACalculateDiagWeights"),
    ("area subtexture", "SM_SHADER_94E0959E38D5F449",
     "cb_vSubsampleIndices);", "float4(0, 0, 0, 0));"),
    ("neighborhood tap", "SM_SHADER_B9F39B5C78D21C8F",
     "(uv, offset, tColor, tBlend);", "(uv, offset.zwxy, tColor, tBlend);"),
    ("pixel coordinates", "SM_SHADER_B13B50AFDAB9794D",
     "SMAA_RT_METRICS.zw * uv", "SMAA_RT_METRICS.wz * uv"),
    ("ultra search extent", "SM_SHADER_5BF46BA97C9B1241", "searchSteps = 64.0", "searchSteps = 32.0"),
    ("edge direction", "SM_SHADER_DEB937EF7D159A34",
     "float4(-1.0, 0.0, 0.0, -1.0)", "float4(1.0, 0.0, 0.0, -1.0)"),
    ("blend direction", "SM_SHADER_FB5A60053508D9DC",
     "float4(1.0, 0.0, 0.0, 1.0)", "float4(0.0, 1.0, 1.0, 0.0)"),
]

BLOOM_DOWNRES_PROBES = [
    ("central texel", "SM_SHADER_C2819A11EE7DA343", "4.0 * SampleInput(uv)", "2.0 * SampleInput(uv)"),
]

BLOOM_FIRST_DOWNRES_PROBES = [
    ("exposure threshold", "SM_SHADER_F5958BB33C48E588",
     "cb_bloom.fMinThreshold, cb_hdr.fGlowy", "cb_bloom.fMinThreshold, 0.0"),
    ("lower right weight", "SM_SHADER_F5958BB33C48E588", "2.0 * ((se.color", "1.0 * ((se.color"),
]

BLOOM_LAST_UPRES_PROBES = [
    ("linear-space addition", "SM_SHADER_586E44C8BFD77C58", "0.2 * bloom", "0.1 * bloom"),
]

BLOOM_UPRES_PROBES = [
    ("diagonal weight", "SM_SHADER_8FB1851178AF344D", "2.0 * sw", "1.0 * sw"),
]

BLOOM_UPRES_DEPTH_PROBES = [
    ("axial depth rejection", "SM_SHADER_33D7BE286F2664A8", "delta > 0.0", "delta < 0.0"),
    ("axial sample radius", "SM_SHADER_33D7BE286F2664A8", "stepSize * float2(0, 2)",
     "stepSize * float2(0, 1)"),
    ("depth mip stride", "SM_SHADER_33D7BE286F2664A8", "depthStep = pixel * 2.0", "depthStep = pixel"),
]

BLUR_DOWN_RES_PROBES = [
    ("diagonal offsets", "SM_SHADER_A98A7D1AF5598D11", "uv - offset", "uv + offset"),
]

BLUR_PUSHMAP_A_PROBES = [
    ("16-depth maximum", "SM_SHADER_DD2F7B5B305C506F", "max(north, south)", "min(north, south)"),
]

BLUR_PUSHMAP_B_PROBES = [
    ("edge fade", "SM_SHADER_41B8B85C5C78D218", "5.0 * edgeDistance", "1.0 * edgeDistance"),
]

BLUR_VOL_A_PROBES = [
    ("occluding neighbor", "SM_SHADER_0F30396C97594B53", "delta > 0.0", "delta < 0.0"),
    ("opposite depth tap", "SM_SHADER_0F30396C97594B53",
     "offsets.uv[3] * depthRadius", "offsets.uv[0] * depthRadius"),
]

BLUR_VOL_B_PROBES = [
    ("depth radius", "SM_SHADER_FFB67C3FFA7B3BF8", "14.0, 3.5", "3.0, 3.5"),
    ("half-size limit", "SM_SHADER_FFB67C3FFA7B3BF8", "cb_vRenderScale * 0.5", "cb_vRenderScale"),
    ("corner weights", "SM_SHADER_FFB67C3FFA7B3BF8", "weights.z;", "weights.y;"),
]

COMPILING_SHADERS_PROBES = [
    ("animation", "SM_SHADER_5E01C1A67EDC70BA", "5.0 * cb_param.fTime", "2.0 * cb_param.fTime"),
]

COPY_AUTO_HDR_PROBES = [
    ("exposure", "SM_SHADER_50AC827622E0E27D", "cb_hdr.fPow);", "1.0);"),
]

COPY_BLEND_PROBES = [
    ("blend order", "SM_SHADER_DEB25849445E6EBB", "lerp(first, second", "lerp(second, first"),
]

COPY_CLOUDS_PROBES = [
    ("dither", "SM_SHADER_3436D40F5E33841C", "noise * average.a", "0.0 * average.a"),
    ("low opacity", "SM_SHADER_3436D40F5E33841C", "sum.a < 9.0", "sum.a < 6.0"),
]

COPY_DEPTH_PROBES = [
    ("depth coordinate", "SM_SHADER_4EEE52EFA1D7FCAE",
     "PointClampClamp, uv", "PointClampClamp, uv.yx"),
]

COPY_DEPTH_RECT_TO_COLOR_PROBES = [
    ("non-square rectangle", "SM_SHADER_9A05534FEEA6B143",
     "cb_rect.width, cb_rect.height", "cb_rect.width, cb_rect.width"),
    ("source offset", "SM_SHADER_9A05534FEEA6B143", "uv * extent + origin", "uv * extent"),
]

COPY_DOWNSCALE_PROBES = [
    ("linear color", "SM_SHADER_1958D8BA81F1A7A4", "0.0).rgb", "0.0).bgr"),
]

COPY_RGBA_PROBES = [
    ("previous viewport", "SM_SHADER_DCFE7233D3C9E4D8", "uv *= cb_vPrevRenderScale;", "uv *= 1.0;"),
    ("green plane", "SM_SHADER_268F0665949E1F73", "color.ggg", "color.rrr"),
    ("alpha plane", "SM_SHADER_56031F96329BF0E4", "color.aaa", "color.rrr"),
    ("independent scales", "SM_SHADER_56031F96329BF0E4",
     "uv *= cb_vPrevRenderScale", "uv *= cb_vPrevRenderScale.yx"),
]

COPY_TO_SHADOW_ATLAS_PROBES = [
    ("last corner", "SM_SHADER_D76700B209090CDA", "corner = rectangle.xw", "corner = rectangle.xy"),
    ("atlas coordinates", "SM_SHADER_4B18F8FC88E998B3",
     "PointClampClamp, uv", "PointClampClamp, uv.yx"),
]

CUBE_MAP_BLEND_PROBES = [
    ("negative Y", "SM_SHADER_AF424468A1CAD78A", "-1.0, negative.y));", "-1.0, positive.y));"),
    ("temporal factor", "SM_SHADER_AF424468A1CAD78A", "previous, current", "current, previous"),
    ("current viewport", "SM_SHADER_D15E411768D362C5", "* cb_vRenderScale", "* cb_vPrevRenderScale"),
]

CUBE_MAP_COMPOSITION_PROBES = [
    ("ground face", "SM_SHADER_968686D0297AD3FE", "float3(uv, 3.0)", "float3(uv, 2.0)"),
    ("sky transition", "SM_SHADER_968686D0297AD3FE", "litDetail, detail.a", "litDetail, 0.0"),
    ("lower left origin", "SM_SHADER_B790B04A3EDBEFED", "float2(0.0, 2.0)", "float2(0.0, -2.0)"),
]

CUBE_MAP_FACE_COMPOSITION_PROBES = [
    ("underwater fog", "SM_SHADER_7731D2E6E5BA63AB", "height < cb_fWaterFogHeight", "false"),
    ("vertical fade", "SM_SHADER_7731D2E6E5BA63AB", "1.0 - fade * fade", "1.0 - fade"),
]

CUBE_MAP_FACE_PRESENT_PROBES = [
    ("radial depth", "SM_SHADER_44F05AD795D638D6", "length(ray)", "depth"),
]

GEN_GI_AO_PROBE_PROBES = [
    ("tangent orientation", "SM_SHADER_4FDD287A2FDB470F",
     "hemisphere * diagonal", "-hemisphere * diagonal"),
    ("openness lower bound", "SM_SHADER_4FDD287A2FDB470F",
     "openness * openness, minimumSampleWeight", "openness * openness, 0.0"),
]

GEN_REFLECTION_PROBE_PROBES = [
    ("roughness", "SM_SHADER_37F176D72167457A", "0.25 * cb_param.fMipLevel", "0.0"),
    ("mirror fold", "SM_SHADER_CCA61E48300995BB", "-uv : uv", "uv : uv"),
    ("cube layer", "SM_SHADER_45A05DC613BF9831",
     "float4(direction, cb_param.fIndex)", "float4(direction, 0.0)"),
    ("hemisphere rotation", "SM_SHADER_1601783FC3FE5C73",
     "tangent * azimuth.x", "tangent * azimuth.y"),
    ("golden angle", "SM_SHADER_1601783FC3FE5C73", "3.0 - sqrt(5.0)", "3.0 - sqrt(6.0)"),
    ("distance feedback", "SM_SHADER_37F176D72167457A",
     "SampleWeight(sampleValue, accumulatedDistance)", "SampleWeight(sampleValue, distance)"),
]

GUI_PROBES = [
    ("background alpha", "SM_SHADER_D85F76B88EAA37D6",
     "vBackgroundColor * uncovered", "vBackgroundColor"),
    ("luminance alpha", "SM_SHADER_9F4111E18A975547", "luminanceAlpha.y", "luminanceAlpha.x"),
    ("tint", "SM_SHADER_7344E94EDF2F7237", "return color *", "return color.bgra *"),
    ("vertex color", "SM_SHADER_35B2B407650686F1", "outputColor = color", "outputColor = color.bgra"),
]

GUI_BLURRY_BACKGROUND_PROBES = [
    ("foreground threshold", "SM_SHADER_1DEFE2DA8EDCE5A5",
     "foreground.a < vViewportMixfactor.z", "foreground.a < 0.0"),
    ("screen coordinates", "SM_SHADER_1DEFE2DA8EDCE5A5",
     "position.xy / vViewportMixfactor.xy", "position.yx / vViewportMixfactor.xy"),
]

GUI_SILHOUETTE_PROBES = [
    ("swapped varyings", "SM_SHADER_F2F3DA293DF0F052",
     "outputTextureCoordinates = textureCoordinates", "outputTextureCoordinates = textureCoordinates.yx"),
    ("tint blend", "SM_SHADER_F06C5C8C86BFB029", "sampled.a), vSilhouetteInput.a", "sampled.a), 0.0"),
]

GUI_TEXTURE_3D_PROBES = [
    ("volume slice", "SM_SHADER_CD1173D2B140064B",
     "float3(textureCoordinates, 0.0)", "float3(textureCoordinates, 1.0)"),
]

GUI_TEXTURE_BOX_ARRAY_PROBES = [
    ("array slice", "SM_SHADER_BA3EDD0E9CA27E90",
     "float3(textureCoordinates, fArrayIndex)", "float3(textureCoordinates, 0.0)"),
    ("sixth array layer", "SM_SHADER_BA3EDD0E9CA27E90",
     "float3(textureCoordinates, fArrayIndex)", "float3(textureCoordinates, min(4.0, fArrayIndex))"),
]

POST_BLUR_PROBES = [
    ("horizontal taps", "SM_SHADER_FAB2017F8A9C057D",
     "position.xy, false, true", "position.xy, true, true"),
    ("vertical taps", "SM_SHADER_CDDB9BB70C2F006D",
     "position.xy, true, true", "position.xy, false, true"),
]

POST_DEPTH_TO_PUSHMAP_PROBES = [
    ("gradient ring", "SM_SHADER_2BC089033084690C", "tap < 5", "tap < 4"),
    ("previous direction decay", "SM_SHADER_2BC089033084690C",
     "sign(previousDirection), -decay", "sign(previousDirection), decay"),
    ("depth history", "SM_SHADER_2BC089033084690C",
     "max(encodedPreviousDepth, centerDepth)", "centerDepth"),
]

POST_DOF_PROBES = [
    ("near blur", "SM_SHADER_00C3B47E3518D4A3", "viewDepth - 0.4", "viewDepth - 0.2"),
    ("far blur", "SM_SHADER_B43DF1F35A9D0CAC", "viewDepth - 25.0", "viewDepth - 125.0"),
    ("outer taps", "SM_SHADER_00C3B47E3518D4A3", "uv + outerStep", "uv - outerStep"),
]

POST_DOWNSAMPLE_PROBES = [
    ("diagonal offsets", "SM_SHADER_561175E2F8C64D62", "uv - offset", "uv + offset"),
    ("vertical filter", "SM_SHADER_20428452DFFCFE3B", "uv, true, false", "uv, false, false"),
]

POST_FXAA_PROBES = [
    ("subpixel position", "SM_SHADER_AD271D5DDB1D1DF2",
     "0.75 * cb_vContainerPixelSize", "0.25 * cb_vContainerPixelSize"),
    ("luma rejection", "SM_SHADER_5098D83798AA5E07",
     "? innerColor : outerColor", "? outerColor : outerColor"),
]

POST_RESOLVE_TRANSPARENCY_PROBES = [
    ("weight normalization", "SM_SHADER_91505A86617B00CA",
     "accumulation / alphaWeight.y", "accumulation"),
    ("zero weight", "SM_SHADER_91505A86617B00CA", ": accumulation;", ": 0.0;"),
]

SAVE_PAUSED_PROBES = [
    ("pulse rate", "SM_SHADER_2862FD86C310D7AF", "4.0 * cb_param.fTime", "2.0 * cb_param.fTime"),
]

SSGI_PREPASS_PROBES = [
    ("cardinal samples", "SM_SHADER_A635D59286C71D59", "float2(0, 2)", "float2(0, -2)"),
    ("normalized depth", "SM_SHADER_A635D59286C71D59",
     "sqrt(saturate((depth - 0.1) / (maxDepth - 0.1)))", "saturate((depth - 0.1) / (maxDepth - 0.1))"),
    ("skip distant surfaces", "SM_SHADER_A635D59286C71D59", "depth > cb_hdr.fMaxDepth", "false"),
]

UPRES_CLOUDS_PROBES = [
    ("quarter pixel", "SM_SHADER_459550458732BE19", "0.25 * cb_vPixelSize", "0.5 * cb_vPixelSize"),
]

PROBES = {
    "main_part": PART_PROBES, "main_character": CHARACTER_PROBES, "main_asset": ASSET_PROBES,
    "main_block": BLOCK_PROBES, "main_slant": SLANT_PROBES, "main_clutter": CLUTTER_PROBES,
    "main_light": LIGHT_PROBES, "main_particles": PARTICLE_PROBES,
    "main_voxel_terrain": TERRAIN_PROBES, "main_line": LINE_PROBES,
    "main_clutter_impostor": CLUTTER_BILLBOARD_PROBES, "main_impostor": IMPOSTOR_PROBES,
    "main_terrain_surface": SURFACE_PROBES, "main_editor_terrain_surface": EDITOR_SURFACE_PROBES,
    "main_text": TEXT_PROBES,
    "main_billboard": BILLBOARD_PROBES,
    "main_debug_drawer": DEBUG_DRAWER_PROBES,
    "main_decals": DECALS_PROBES,
    "copy_lut_brightness": COPY_LUT_BRIGHTNESS_PROBES,
    "ssgi_cascade": [],  # Every permutation has marker probes.
    "ssgi_denoise": SSGI_DENOISE_PROBES,
    "indirect_temporal": INDIRECT_TEMPORAL_PROBES,
    "post_sky": POST_SKY_PROBES,
    "post_clouds": POST_CLOUDS_PROBES,
    "post_godrays": POST_GODRAYS_PROBES,
    "post_composition": POST_COMPOSITION_PROBES,
    "post_volumetric": POST_VOLUMETRIC_PROBES,
    "indirect_cascade_upscale": INDIRECT_CASCADE_UPSCALE_PROBES,
    "indirect_light": INDIRECT_LIGHT_PROBES,
    "cmp_auto_hdr": CMP_AUTO_HDR_PROBES,
    "cmp_update_reflection": CMP_UPDATE_REFLECTION_PROBES,
    "cmp_water_normal": CMP_WATER_NORMAL_PROBES,
    "cmp_normal_mips": CMP_NORMAL_MIPS_PROBES,
    "cmp_depth_bounds": CMP_DEPTH_BOUNDS_PROBES,
    "cmp_hzb_hdr": CMP_HZB_HDR_PROBES,
    "cmp_cluster_culling": CMP_CLUSTER_CULLING_PROBES,
    "cmp_fft_butterfly_shared": CMP_FFT_BUTTERFLY_SHARED_PROBES,
    "cmp_water_init_spectrum": CMP_WATER_INIT_SPECTRUM_PROBES,
    "cmp_fsr": CMP_FSR_PROBES,
    "cmp_cluster_to_volumetrics": CMP_CLUSTER_TO_VOLUMETRICS_PROBES,
    "post_smaa": POST_SMAA_PROBES,
    "bloom_downres": BLOOM_DOWNRES_PROBES,
    "bloom_first_downres": BLOOM_FIRST_DOWNRES_PROBES,
    "bloom_last_upres": BLOOM_LAST_UPRES_PROBES,
    "bloom_upres": BLOOM_UPRES_PROBES,
    "bloom_upres_depth": BLOOM_UPRES_DEPTH_PROBES,
    "blur_down_res": BLUR_DOWN_RES_PROBES,
    "blur_pushmap_a": BLUR_PUSHMAP_A_PROBES,
    "blur_pushmap_b": BLUR_PUSHMAP_B_PROBES,
    "blur_vol_a": BLUR_VOL_A_PROBES,
    "blur_vol_b": BLUR_VOL_B_PROBES,
    "compiling_shaders": COMPILING_SHADERS_PROBES,
    "copy_auto_hdr": COPY_AUTO_HDR_PROBES,
    "copy_blend": COPY_BLEND_PROBES,
    "copy_clouds": COPY_CLOUDS_PROBES,
    "copy_depth": COPY_DEPTH_PROBES,
    "copy_depth_rect_to_color": COPY_DEPTH_RECT_TO_COLOR_PROBES,
    "copy_downscale": COPY_DOWNSCALE_PROBES,
    "copy_rgba": COPY_RGBA_PROBES,
    "copy_to_shadow_atlas": COPY_TO_SHADOW_ATLAS_PROBES,
    "cube_map_blend": CUBE_MAP_BLEND_PROBES,
    "cube_map_composition": CUBE_MAP_COMPOSITION_PROBES,
    "cube_map_face_composition": CUBE_MAP_FACE_COMPOSITION_PROBES,
    "cube_map_face_present": CUBE_MAP_FACE_PRESENT_PROBES,
    "gen_gi_ao_probe": GEN_GI_AO_PROBE_PROBES,
    "gen_reflection_probe": GEN_REFLECTION_PROBE_PROBES,
    "gui": GUI_PROBES,
    "gui_blurry_background": GUI_BLURRY_BACKGROUND_PROBES,
    "gui_silhouette": GUI_SILHOUETTE_PROBES,
    "gui_texture_3d": GUI_TEXTURE_3D_PROBES,
    "gui_texture_box_array": GUI_TEXTURE_BOX_ARRAY_PROBES,
    "post_blur": POST_BLUR_PROBES,
    "post_depth_to_pushmap": POST_DEPTH_TO_PUSHMAP_PROBES,
    "post_dof": POST_DOF_PROBES,
    "post_downsample": POST_DOWNSAMPLE_PROBES,
    "post_fxaa": POST_FXAA_PROBES,
    "post_resolve_transparency": POST_RESOLVE_TRANSPARENCY_PROBES,
    "save_paused": SAVE_PAUSED_PROBES,
    "ssgi_prepass": SSGI_PREPASS_PROBES,
    "upres_clouds": UPRES_CLOUDS_PROBES,
}


# Some caches add new combinations of existing feature flags. Exercise a
# representative vertex for each of these paths whenever the cache has one.
VERTEX_PROBES = {
    "main_part": [
        ({"TRANSFER_OCCLUSION", "VS_INVERT_OCCLUSION"}, "inverted occlusion",
         "1.0 - result.occlusion", "result.occlusion"),
    ],
    "main_asset": [
        # The cutoff also reads the low half of Z. Only change the last
        # component of the uint3 that feeds the position and normal deltas.
        ({"TRANSFER_NORMAL", "VS_POSE_2_ANIM"}, "third pose weight",
         "vertex.instance.z & 65535u);", "0u);"),
    ],
}


def vertex_probes(module: str, records: list[dict]):
    for features, label, original, edit in VERTEX_PROBES.get(module, []):
        match = next((
            s for s in records
            if s["stage"] == "vertex" and features.issubset(s["defines"])
        ), None)
        if match:
            yield label, match["selector"], original, edit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--cases", type=int, default=64)
    parser.add_argument("--module", choices=PROBES, action="append")
    parser.add_argument(
        "--check-markers", action="store_true",
        help="only check mutation sites in specialized HLSL, without using a D3D11 device",
    )
    parser.add_argument("--warp", action="store_true")
    parser.add_argument("--bitwise", action="store_true", help="require identical readback bits")
    parser.add_argument(
        "--prove", action="store_true",
        help="prove each baseline and fail if the validator accepts a device-observable mutation",
    )
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.check_markers and (args.report or args.prove):
        parser.error("--check-markers does not run probes or create proof reports")
    verify_output(args.corpus, verify_hlsl_fingerprints=False)
    manifest = json.loads((args.corpus / "manifest.json").read_text(encoding="utf-8"))
    edits = {}
    for module in args.module or PROBES:
        records = [s for s in manifest["shaders"] if s["source_name"] == module]
        edits[module] = [*PROBES[module], *vertex_probes(module, records)]
    try:
        batches = prepare_probes(args.corpus, manifest, edits)
    except ToolchainError as error:
        parser.error(str(error))
    print(f"Located {sum(len(b.edits) for b in batches)} edits in {len(batches)} modules", flush=True)
    if args.check_markers:
        return 0
    results = [
        row for batch in batches
        for row in run_probes(
            args.corpus, manifest, args.cases, args.warp, batch,
            prove=args.prove, bitwise=args.bitwise,
        )
    ]
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 0 if all(row["reached"] for row in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
