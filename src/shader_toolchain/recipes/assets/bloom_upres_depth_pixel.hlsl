// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"

SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
Texture2D<float3> lowResolutionBloom : register(t0);
Texture2D<float> hierarchicalDepth : register(t1);
// SM_BINDINGS_END

float3 SampleBloom(float2 uv)
{
    return lowResolutionBloom.SampleLevel(
        LinearClampClamp, min(cb_vUvLimitMipDown, uv), 0.0
    );
}

float4 DepthWeights(
    float4 neighborDepth, float centerDepth, float tolerance, float scale
)
{
    float4 delta = neighborDepth - centerDepth;
    float4 weights = 1.0 - saturate(delta / tolerance);
    weights = delta > 0.0 ? weights : 1.0;
    return scale * weights;
}

float ReadDepth(float2 uv)
{
    return hierarchicalDepth.SampleLevel(PointClampClamp, uv, 1.0);
}

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float2 pixel = cb_vPixelSizeMipDown * cb_vDownScaleing;
    float centerDepth = ReadDepth(uv);
    float tolerance = max(0.01, 0.1 * (centerDepth * centerDepth));

    // The depth mip uses twice the bloom texel stride.
    float2 nw = float2(-1, -1) * pixel;
    float2 ne = float2(1, -1) * pixel;
    float2 sw = float2(-1, 1) * pixel;
    float2 se = float2(1, 1) * pixel;
    float2 south = float2(0, 2) * pixel;
    float2 north = float2(0, -2) * pixel;
    float2 west = float2(-2, 0) * pixel;
    float2 east = float2(2, 0) * pixel;
    float4 diagonal = DepthWeights(float4(
        ReadDepth(uv + 2.0 * nw), ReadDepth(uv + 2.0 * ne),
        ReadDepth(uv + 2.0 * sw), ReadDepth(uv + 2.0 * se)),
        centerDepth, tolerance, 2.0);
    float4 cardinal = DepthWeights(float4(
        ReadDepth(uv + 2.0 * south), ReadDepth(uv + 2.0 * north),
        ReadDepth(uv + 2.0 * west), ReadDepth(uv + 2.0 * east)),
        centerDepth, tolerance, 1.0);

    float3 corners = SampleBloom(uv + nw) * diagonal.x + SampleBloom(uv + ne) * diagonal.y;
    corners += SampleBloom(uv + sw) * diagonal.z;
    corners += SampleBloom(uv + se) * diagonal.w;
    float cornerWeight = diagonal.x + diagonal.y + diagonal.z + diagonal.w;
    float3 center = lowResolutionBloom.SampleLevel(LinearClampClamp, uv, 0.0);
    corners += 4.0 * center;
    cornerWeight += 4.0;

    float3 sides = SampleBloom(uv + south) * cardinal.x + SampleBloom(uv + north) * cardinal.y;
    sides += SampleBloom(uv + west) * cardinal.z;
    sides += SampleBloom(uv + east) * cardinal.w;
    float sideWeight = cardinal.x + cardinal.y + cardinal.z + cardinal.w;
    return (corners + sides) / (cornerWeight + sideWeight);
}
