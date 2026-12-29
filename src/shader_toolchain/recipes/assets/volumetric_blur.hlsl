// SM_BINDINGS_BEGIN
#include "projection_abi.hlsl"

SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
Texture2D<float3> volumetrics : register(t0);
Texture2D<float> hierarchicalDepth : register(t1);
// SM_BINDINGS_END

float ReadVolumeDepth(float2 uv)
{
    return hierarchicalDepth.SampleLevel(PointClampClamp, uv, 2.0);
}

// A closer sample on the reverse-Z pyramid can occlude the center.
// The other side of a depth edge keeps its full weight.
float4 VolumeWeights(float2 uv, float2 pixel, float radius)
{
    float center = ReadVolumeDepth(uv);
    float4 neighbors = float4(
        ReadVolumeDepth(uv + pixel * float2(-radius, -radius)),
        ReadVolumeDepth(uv + pixel * float2(radius, -radius)),
        ReadVolumeDepth(uv + pixel * float2(-radius, radius)),
        ReadVolumeDepth(uv + pixel * float2(radius, radius))
    );
    float4 delta = neighbors - center;
    float tolerance = max(0.01, 0.1 * (center * center));
    float4 weights = 1.0 - saturate(delta / tolerance);
    return delta > 0.0 ? weights + weights : 2.0;
}

float3 ReadVolume(float2 uv, float2 limit)
{
    return volumetrics.SampleLevel(LinearClampClamp, min(limit, uv), 0.0);
}

float3 FilterVolumetrics(
    float2 depthUv, float2 uv, float2 limit, float depthRadius, float colorRadius
)
{
    float2 pixel = cb_vDownScaleing * cb_vPixelSizeMipUp;
    float4 weights = VolumeWeights(depthUv, pixel, depthRadius);
    float3 nw = ReadVolume(uv + pixel * float2(-colorRadius, -colorRadius), limit);
    float3 ne = ReadVolume(uv + pixel * float2(colorRadius, -colorRadius), limit);
    float3 sw = ReadVolume(uv + pixel * float2(-colorRadius, colorRadius), limit);
    float3 se = ReadVolume(uv + pixel * float2(colorRadius, colorRadius), limit);
    float3 center = volumetrics.SampleLevel(LinearClampClamp, uv, 0.0);

    float3 sum = nw * weights.x + ne * weights.y;
    sum += sw * weights.z;
    sum += se * weights.w;
    sum += center * 4.0;
    return sum / (4.0 + dot(weights, 1.0));
}
