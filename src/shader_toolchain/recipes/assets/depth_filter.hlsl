// SM_BINDINGS_BEGIN
#include "projection_abi.hlsl"

SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
Texture2D<float3> tIn : register(t0);
Texture2D<float> tHzb : register(t1);
// SM_BINDINGS_END

// Each coordinate corresponds to the same lane of the depth and weight vectors.
struct FilterTaps
{
    float2 uv[4];
};

// Top left, top right, bottom left, bottom right.
FilterTaps DiagonalOffsets(float2 stepSize)
{
    FilterTaps taps;
    taps.uv[0] = stepSize * float2(-1, -1);
    taps.uv[1] = stepSize * float2(1, -1);
    taps.uv[2] = stepSize * float2(-1, 1);
    taps.uv[3] = stepSize * float2(1, 1);
    return taps;
}

float ReadDepth(float2 uv, float mip)
{
    return tHzb.SampleLevel(PointClampClamp, uv, mip);
}

// A closer sample on the reverse-Z pyramid can occlude the center.
// Neighbors on the far side of the edge keep their full weight.
float4 DepthWeights(FilterTaps taps, float mip, float center, float peak)
{
    float4 neighbors = float4(
        ReadDepth(taps.uv[0], mip), ReadDepth(taps.uv[1], mip),
        ReadDepth(taps.uv[2], mip), ReadDepth(taps.uv[3], mip)
    );
    float4 delta = neighbors - center;
    float tolerance = max(0.01, 0.1 * (center * center));
    float4 weights = 1.0 - saturate(delta / tolerance);
    return delta > 0.0 ? peak * weights : peak;
}

float3 ReadColor(float2 uv, float2 limit)
{
    return tIn.SampleLevel(LinearClampClamp, min(uv, limit), 0.0);
}

float3 WeightedColor(FilterTaps taps, float2 limit, float4 weights)
{
    float3 sum = ReadColor(taps.uv[0], limit) * weights.x;
    sum += ReadColor(taps.uv[1], limit) * weights.y;
    sum += ReadColor(taps.uv[2], limit) * weights.z;
    sum += ReadColor(taps.uv[3], limit) * weights.w;
    return sum;
}
