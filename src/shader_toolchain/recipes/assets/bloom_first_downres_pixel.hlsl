// SM_BINDINGS_BEGIN
#include "include/post_fxaa_abi.hlsl"
#include "include/perframe_abi.hlsl"
#include "include/hdr_abi.hlsl"

SamplerState PointClamp : register(s1);
SamplerState LinearClamp : register(s6);
Texture2D<float3> colorTexture : register(t0);
Texture2D<float> glowTexture : register(t1);
Texture2D<float> hierarchicalDepth : register(t2);
// SM_BINDINGS_END

struct BloomSample
{
    float3 color;
    float weight;
};

float3 DecodeHdrColor(float3 color)
{
    color = saturate(color);
    color = exp2(hdr.exponent * log2(color));
    color = saturate(hdr.inverseRange * (color - hdr.baseValue));
    return exp2(2.20000005 * log2(color));
}

BloomSample SampleBloom(
    float2 uv,
    float distanceScale,
    float threshold,
    float inverseThreshold)
{
    uv = min(cb_vUvLimitMipUp, uv);

    BloomSample sample;
    float glow = glowTexture.SampleLevel(LinearClamp, uv, 0);
    sample.color = DecodeHdrColor(colorTexture.SampleLevel(LinearClamp, uv, 0));

    float linearGlow = min(1.0, 2.00802994 * glow);
    float curvedGlow = saturate(2.00802994 * (glow - 0.5));
    float glowWeight = (linearGlow + cb_bloom.fGlowCurveMax * curvedGlow) * distanceScale;

    float luminance = dot(sample.color, float3(0.212599993, 0.715200007, 0.0722000003));
    float thresholdWeight = max(0.0, luminance - threshold) * inverseThreshold;
    thresholdWeight *= cb_bloom.fThresholdScale;
    sample.weight = max(glowWeight, thresholdWeight);
    return sample;
}

float3 CombineKernel(BloomSample a, BloomSample b, BloomSample c, BloomSample d)
{
    float4 weights = float4(a.weight, b.weight, c.weight, d.weight);
    float weightSum = dot(weights, 1.0);
    float4 normalizedWeights = weightSum != 0.0 ? weights / weightSum : 0.0;

    float3 result = (b.weight * b.color) * normalizedWeights.y;
    result = (a.weight * a.color) * normalizedWeights.x + result;
    result = (c.weight * c.color) * normalizedWeights.z + result;
    result = 2.0 * ((d.weight * d.color) * normalizedWeights.w) + result;
    return result;
}

float3 BloomQuad(float2 uv, float2 pixel, float distanceScale, float threshold, float inverseThreshold)
{
    float2 nw = uv - pixel;
    float2 ne = uv + float2(pixel.x, -pixel.y);
    float2 sw = uv + float2(-pixel.x, pixel.y);
    float2 se = uv + pixel;
    return CombineKernel(
        SampleBloom(nw, distanceScale, threshold, inverseThreshold),
        SampleBloom(ne, distanceScale, threshold, inverseThreshold),
        SampleBloom(sw, distanceScale, threshold, inverseThreshold),
        SampleBloom(se, distanceScale, threshold, inverseThreshold));
}

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float depth = hierarchicalDepth.SampleLevel(PointClamp, uv, 3);
    float distance = saturate(cb_bloom.fDistanceRcp * depth);
    distance *= distance;
    distance *= distance;

    float glowRange = cb_bloom.fFarGlow - cb_bloom.fBaseGlow;
    float distanceScale = cb_bloom.fBaseGlow + glowRange * distance;
    float threshold = lerp(cb_bloom.fMaxThreshold, cb_bloom.fMinThreshold, hdr.glowy);
    float inverseThreshold = rcp(threshold);
    float2 pixel = cb_vPixelSizeMipUp * cb_vDownScaleing;
    float2 nw = uv - pixel;
    float2 ne = uv + float2(pixel.x, -pixel.y);
    float2 sw = uv + float2(-pixel.x, pixel.y);
    float2 se = uv + pixel;

    // The center quad contributes four times as much as each corner quad.
    float3 northWest = BloomQuad(nw, pixel, distanceScale, threshold, inverseThreshold);
    float3 northEast = BloomQuad(ne, pixel, distanceScale, threshold, inverseThreshold);
    float3 southWest = BloomQuad(sw, pixel, distanceScale, threshold, inverseThreshold);
    float3 southEast = BloomQuad(se, pixel, distanceScale, threshold, inverseThreshold);
    float3 central = BloomQuad(uv, pixel, distanceScale, threshold, inverseThreshold);
    float3 combined = 4.0 * central + northWest;
    combined += northEast;
    combined += southWest;
    combined += southEast;
    return combined * 0.125;
}
