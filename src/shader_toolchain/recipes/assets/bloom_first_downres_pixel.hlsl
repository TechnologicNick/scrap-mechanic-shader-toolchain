// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"
#include "include/perframe_abi.hlsl"
#include "include/auto_hdr_abi.hlsl"

SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
Texture2D<float3> tColor : register(t0);
Texture2D<float> tGlow : register(t1);
Texture2D<float> tHzb : register(t2);
// SM_BINDINGS_END

struct BloomSample
{
    float3 color;
    float glow;
};

#include "include/hdr_decode.hlsl"

BloomSample SampleBloom(float2 uv)
{
    uv = min(cb_vUvLimitMipUp, uv);
    BloomSample sample;
    sample.glow = tGlow.SampleLevel(LinearClampClamp, uv, 0);
    sample.color = DecodeHdrColor(tColor.SampleLevel(LinearClampClamp, uv, 0));
    return sample;
}

float ThresholdWeight(float3 color, float threshold)
{
    float luminance = dot(color, float3(0.2126, 0.7152, 0.0722));
    float excess = max(0.0, luminance - threshold) * rcp(threshold);
    return excess * cb_bloom.fThresholdScale;
}

float3 CombineBloom(BloomSample nw, BloomSample ne, BloomSample sw, BloomSample se,
                    float distanceScale, float threshold)
{
    float4 glow = float4(nw.glow, ne.glow, sw.glow, se.glow);
    float4 linearGlow = min(1.0, 2.00803 * glow);
    float4 curvedGlow = saturate(2.00803 * (glow - 0.5));
    float4 glowWeight = (linearGlow + curvedGlow * cb_bloom.fGlowCurveMax) * distanceScale;

    float4 weights;
    weights.x = max(glowWeight.x, ThresholdWeight(nw.color, threshold));
    weights.y = max(glowWeight.y, ThresholdWeight(ne.color, threshold));
    weights.z = max(glowWeight.z, ThresholdWeight(sw.color, threshold));
    weights.w = max(glowWeight.w, ThresholdWeight(se.color, threshold));

    float weightSum = dot(weights, 1.0);
    float4 normalizedWeights = bool(weightSum) ? weights / weightSum : 0.0;

    // Each tap is scaled by both its raw and normalized weight.
    // The southeast tap contributes twice in every quad.
    float3 result = (ne.color * weights.y) * normalizedWeights.y;
    result = (nw.color * weights.x) * normalizedWeights.x + result;
    result = (sw.color * weights.z) * normalizedWeights.z + result;
    result = 2.0 * ((se.color * weights.w) * normalizedWeights.w) + result;
    return result;
}

struct FilterCorners
{
    float2 nw;
    float2 ne;
    float2 sw;
    float2 se;
};

FilterCorners QuadCorners(float2 uv, float2 offset)
{
    FilterCorners corners;
    corners.nw = uv + float2(-offset.x, -offset.y);
    corners.ne = uv + float2(offset.x, -offset.y);
    corners.sw = uv + float2(-offset.x, offset.y);
    corners.se = uv + float2(offset.x, offset.y);
    return corners;
}

float3 BloomQuad(float2 uv, float2 pixel, float distanceScale, float threshold)
{
    FilterCorners corners = QuadCorners(uv, pixel);
    return CombineBloom(SampleBloom(corners.nw), SampleBloom(corners.ne),
                         SampleBloom(corners.sw), SampleBloom(corners.se), distanceScale, threshold);
}

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float depth = tHzb.SampleLevel(PointClampClamp, uv, 3);
    float distance = saturate(cb_bloom.fDistanceRcp * depth);
    distance *= distance;
    distance *= distance;

    float glowRange = cb_bloom.fFarGlow - cb_bloom.fBaseGlow;
    float distanceScale = cb_bloom.fBaseGlow + glowRange * distance;
    float threshold = lerp(cb_bloom.fMaxThreshold, cb_bloom.fMinThreshold, cb_hdr.fGlowy);
    float2 pixel = cb_vPixelSizeMipUp * cb_vDownScaleing;
    FilterCorners corners = QuadCorners(uv, pixel);

    // The center quad contributes four times as much as each corner quad.
    float3 northWest = BloomQuad(corners.nw, pixel, distanceScale, threshold);
    float3 northEast = BloomQuad(corners.ne, pixel, distanceScale, threshold);
    float3 southWest = BloomQuad(corners.sw, pixel, distanceScale, threshold);
    float3 southEast = BloomQuad(corners.se, pixel, distanceScale, threshold);
    float3 central = BloomQuad(uv, pixel, distanceScale, threshold);
    float3 combined = 4.0 * central + northWest;
    combined += northEast;
    combined += southWest;
    combined += southEast;
    return combined * 0.125;
}
