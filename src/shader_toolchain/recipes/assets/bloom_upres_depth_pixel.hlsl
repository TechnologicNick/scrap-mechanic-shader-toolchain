#include "include/depth_filter.hlsl"

FilterTaps OffsetTaps(float2 uv, FilterTaps offsets)
{
    [unroll]
    for (uint i = 0; i < 4; ++i)
        offsets.uv[i] += uv;
    return offsets;
}

// The four outer taps run south, north, west and east.
FilterTaps AxialOffsets(float2 stepSize)
{
    FilterTaps taps;
    taps.uv[0] = stepSize * float2(0, 2);
    taps.uv[1] = stepSize * float2(0, -2);
    taps.uv[2] = stepSize * float2(-2, 0);
    taps.uv[3] = stepSize * float2(2, 0);
    return taps;
}

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float2 pixel = cb_vPixelSizeMipDown * cb_vDownScaleing;
    // The depth mip uses twice the bloom texel stride.
    float2 depthStep = pixel * 2.0;
    float centerDepth = ReadDepth(uv, 1.0);

    FilterTaps depthCorners = OffsetTaps(uv, DiagonalOffsets(depthStep));
    FilterTaps depthSides = OffsetTaps(uv, AxialOffsets(depthStep));
    float4 diagonal = DepthWeights(depthCorners, 1.0, centerDepth, 2.0);
    float4 cardinal = DepthWeights(depthSides, 1.0, centerDepth, 1.0);

    FilterTaps corners = OffsetTaps(uv, DiagonalOffsets(pixel));
    FilterTaps sides = OffsetTaps(uv, AxialOffsets(pixel));
    float3 cornerSum = WeightedColor(corners, cb_vUvLimitMipDown, diagonal);
    float cornerWeight = diagonal.x + diagonal.y + diagonal.z + diagonal.w;
    float3 center = tIn.SampleLevel(LinearClampClamp, uv, 0.0);
    cornerSum += 4.0 * center;
    cornerWeight += 4.0;

    float3 sideSum = WeightedColor(sides, cb_vUvLimitMipDown, cardinal);
    float sideWeight = cardinal.x + cardinal.y + cardinal.z + cardinal.w;
    return (cornerSum + sideSum) / (cornerWeight + sideWeight);
}
