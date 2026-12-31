// SM_BINDINGS_BEGIN
#include "projection_abi.hlsl"

SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
Texture2D<float3> tIn : register(t0);
Texture2D<float> tHzb : register(t1);
// SM_BINDINGS_END

float ReadVolumeDepth(float2 uv)
{
    return tHzb.SampleLevel(PointClampClamp, uv, 2.0);
}

// A closer sample on the reverse-Z pyramid can occlude the center.
// The other side of a depth edge keeps its full weight.
float4 VolumeWeights(float2 uv, float2 pixel, float radius)
{
    float center = ReadVolumeDepth(uv);
    float4 neighbors = float4(
        ReadVolumeDepth(uv + (-radius) * pixel),
        ReadVolumeDepth(uv + float2(radius * pixel.x, -radius * pixel.y)),
        ReadVolumeDepth(uv + float2(-radius * pixel.x, radius * pixel.y)),
        ReadVolumeDepth(uv + radius * pixel)
    );
    float4 delta = neighbors - center;
    float tolerance = max(0.01, 0.1 * (center * center));
    float4 weights = 1.0 - saturate(delta / tolerance);
    return delta > 0.0 ? weights + weights : 2.0;
}

float3 ReadVolume(float2 uv, float2 limit)
{
    return tIn.SampleLevel(LinearClampClamp, min(uv, limit), 0.0);
}

float3 FilterVolumetrics(
    float2 depthUv, float2 uv, float2 limit, float depthRadius, float colorRadius
)
{
    float2 pixel = cb_vDownScaleing * cb_vPixelSizeMipUp;
    float4 weights = VolumeWeights(depthUv, pixel, depthRadius);

    // Reuse the two corners to address all four taps in the color buffer.
    float2 colorMin = uv + (-colorRadius) * pixel;
    float2 colorMax = uv + colorRadius * pixel;
    float3 nw = ReadVolume(colorMin, limit);
    float3 ne = ReadVolume(float2(colorMax.x, colorMin.y), limit);
    float3 sw = ReadVolume(float2(colorMin.x, colorMax.y), limit);
    float3 se = ReadVolume(colorMax, limit);
    float3 center = tIn.SampleLevel(LinearClampClamp, uv, 0.0);

    float3 sum = nw * weights.x + ne * weights.y;
    sum += sw * weights.z;
    sum += se * weights.w;
    sum += center * 4.0;
    return sum / (4.0 + dot(weights, 1.0));
}
