// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"
#include "include/perframe_abi.hlsl"
#include "include/auto_hdr_abi.hlsl"

SamplerState PointClampClamp : register(s1);
Texture2D<float3> tColor : register(t0);
Texture2D<float> tGlow : register(t1);
Texture2D<float> tHzb : register(t2);
// SM_BINDINGS_END

#include "include/ssgi_codec.hlsl"

struct IndirectWeights
{
    float glowScale;
    float chromaRange;
    float minimum;
    float maximum;
};

float3 WeightedColor(float2 uv, IndirectWeights weights)
{
    float glow = tGlow.SampleLevel(PointClampClamp, uv, 0.0);
    glow = min(1.0, 2.00803 * glow) * weights.glowScale;
    float3 color = tColor.SampleLevel(PointClampClamp, uv, 0.0);
    float chroma = dot(abs(color - color.yzx), 1.0 / 3.0);
    float amount = saturate(chroma / weights.chromaRange);
    float chromaWeight = lerp(weights.minimum, weights.maximum, amount);
    float glowBoost = clamp(chromaWeight / weights.maximum, 0.5, 1.0);
    return color * max(chromaWeight, glow * glowBoost);
}

float2 mainPS(
    float4 position : SV_Position,
    float2 uv : UV0,
    float2 unscaledUv : UNSCALED_UV0
) : SV_Target0
{
    float depth = tHzb.SampleLevel(PointClampClamp, uv, 0.0).r;
    if (depth > cb_hdr.fMaxDepth)
    {
        return CASCADE_SKY;
    }

    float2 pixel = cb_vDownScaleing * cb_vPixelSizeMipUp;
    IndirectWeights weights;
    weights.glowScale = saturate(0.5 * cb_hdr.fHDRSignal) * 64.0 + 32.0;
    weights.chromaRange = cb_hdr.fHDRSignal * 1.5 + 0.5;
    weights.maximum = cb_hdr.fHDRSignal * (cb_fTodFactor + cb_fTodFactor) + 4.5;
    weights.minimum = cb_fTodFactor * 0.5 + 0.5;

    float3 sum = WeightedColor(uv + pixel * float2(0, -2), weights);
    sum += WeightedColor(uv + pixel * float2(-2, 0), weights);
    sum += WeightedColor(uv + pixel * float2(2, 0), weights);
    sum += WeightedColor(uv + pixel * float2(0, 2), weights);
    float3 indirectColor = sum * 0.25;
    float encoded = EncodeCascadeIndirect(indirectColor);
    return float2(encoded, EncodeCascadeDepth(depth, cb_hdr.fMaxDepth));
}
