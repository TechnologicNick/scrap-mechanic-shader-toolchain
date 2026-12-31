// Decal tint stores red in the low byte and alpha in the high byte.
float4 DecodeTint(uint rgba)
{
    float4 result;
    result.r = (rgba & 255) / 255.0;
    result.g = ((rgba >> 8) & 255) / 255.0;
    result.b = ((rgba >> 16) & 255) / 255.0;
    result.a = (rgba >> 24) / 255.0;
    return result;
}

#if PS_DIFFUSE_OUTPUT || PS_NORMAL_OUTPUT || PS_MATERIAL_OUTPUT
#define SM_DECAL_COLOR 1
struct DecalOutput
{
#if PS_DIFFUSE_OUTPUT
    float4 diffuse : SV_Target0;
#endif
#if PS_NORMAL_OUTPUT
    float2 normal : SV_Target1;
#endif
#if PS_MATERIAL_OUTPUT
    float4 material : SV_Target2;
#endif
};
#endif

float3 ReconstructViewPosition(float2 bottomLeftUv, float distance)
{
    float2 corner = cb_vNearFarViewCorner.zw * (bottomLeftUv * 2.0 - 1.0);
#if ORTHO
    return float3(corner + cb_vViewTranslate, -distance);
#else
    return float3(corner * distance, -distance);
#endif
}

float3 ViewToDecal(float3 viewPosition, uint decalIndex)
{
    float4 homogeneous = float4(viewPosition, 1.0);
    return float3(
        dot(cb_arrDecals[decalIndex].Row0Inv, homogeneous),
        dot(cb_arrDecals[decalIndex].Row1Inv, homogeneous),
        dot(cb_arrDecals[decalIndex].Row2Inv, homogeneous));
}

float2 AtlasUv(float2 localPosition, uint decalIndex)
{
    float4 region = cb_arrDecals[decalIndex].vUvRegion;
    return region.xy + (localPosition + 0.5) * region.zw;
}

float AtlasMip(DecalVaryings input, float distance, float2 uv)
{
    // Project the diagonal neighbor at the center's depth to keep sharp
    // scene-depth discontinuities out of the texture footprint.
    float2 next = input.screenUv + cb_vContainerPixelSize;
    float3 neighbor = ReconstructViewPosition(float2(next.x, 1.0 - next.y), distance);
    float2 local = ViewToDecal(neighbor, input.decalIndex).xy;
    float2 delta = (AtlasUv(local, input.decalIndex) - uv) * 2048.0;
    return 0.5 * log2(dot(delta, delta)) + cb_fMipBias;
}

#if PS_NORMAL_OUTPUT
float2 ApplyDecalNormal(float3 position, float2 uv, float2 detail, float2 packedNormal)
{
    float3 normal = DecodeOctNormal(packedNormal);
    float3 dx = ddx_coarse(-position);
    float3 dy = ddy_coarse(-position);
    float3 acrossY = cross(dy, normal);
    float3 acrossX = cross(normal, dx);
    float2 duvX = ddx_coarse(uv);
    float2 duvY = ddy_coarse(uv);
    float3 tangent = acrossY * duvX.x + acrossX * duvY.x;
    float3 bitangent = acrossY * duvX.y + acrossX * duvY.y;
    float scale = rsqrt(max(dot(tangent, tangent), dot(bitangent, bitangent)));
    float3 slope = detail.x * (tangent * scale) + detail.y * (bitangent * scale);
    float z = sqrt(max(0.0, 1.0 - dot(detail, detail)));
    return EncodeViewNormal(normalize(slope + z * normal));
}
#endif

#if SM_DECAL_COLOR
DecalOutput mainPS(DecalVaryings input)
#else
void mainPS(DecalVaryings input)
#endif
{
    uint2 pixel = (uint2)(input.screenUv * (float2)cb_vuViewportSize);
    float depth = tDepth.Load(int3(pixel, 0));
    float distance = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + depth);
    float2 uv = input.screenUv * float2(1.0, -1.0) + float2(0.0, 1.0);
    float3 viewPosition = ReconstructViewPosition(uv, distance);
    float3 local = ViewToDecal(viewPosition, input.decalIndex);
    clip(0.5 - abs(local));

#if SM_DECAL_COLOR
    DecalOutput output;
    float2 atlasUv = AtlasUv(local.xy, input.decalIndex);
    float mip = AtlasMip(input, distance, atlasUv);
    uint4 layers = cb_arrDecals[input.decalIndex].vArrayIndicesColor;

#if PS_DIFFUSE_OUTPUT || PS_MATERIAL_OUTPUT
    float4 tint = DecodeTint(layers.w);
    float4 diffuse = tDif.SampleLevel(LinearClampClamp, float3(atlasUv, layers.x), mip) * tint;
#endif
#if PS_NORMAL_OUTPUT
    float2 detail = tNor.SampleLevel(LinearClampClamp, float3(atlasUv, layers.y), mip);
    detail = detail * (254.0 / 255.0 * 2.0) - 1.0;
    float2 base = tGbufferNormal.Load(int3(pixel, 0));
#endif
#if PS_SAMPLE_AGS || PS_MATERIAL_OUTPUT
    float3 ags = tAgs.SampleLevel(LinearClampClamp, float3(atlasUv, layers.z), mip);
#endif

#if PS_DIFFUSE_OUTPUT
    output.diffuse = diffuse;
#if PS_SAMPLE_AGS || PS_MATERIAL_OUTPUT
    output.diffuse.rgb *= ags.x;
#endif
#endif
#if PS_MATERIAL_OUTPUT
    output.material = float4(ags.zy * ags.x, 0.0, diffuse.a);
#endif
#if PS_NORMAL_OUTPUT
    output.normal = ApplyDecalNormal(viewPosition, atlasUv, detail, base);
#endif
    return output;
#endif
}
