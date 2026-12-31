#include "depth_filter.hlsl"

float3 FilterVolumetrics(
    float2 depthUv, float2 uv, float2 limit, float depthRadius, float colorRadius
)
{
    float2 pixel = cb_vPixelSizeMipUp * cb_vDownScaleing;
    float centerDepth = ReadDepth(depthUv, 2.0);
    FilterTaps offsets = DiagonalOffsets(pixel);

    // Pair depth and color coordinates so FXC can pack the two radii
    // into the same vector multiply-adds.
    FilterTaps depth;
    FilterTaps color;
    depth.uv[0] = depthUv + offsets.uv[0] * depthRadius;
    depth.uv[1] = depthUv + offsets.uv[1] * depthRadius;
    depth.uv[2] = depthUv + offsets.uv[2] * depthRadius;
    color.uv[0] = uv + offsets.uv[0] * colorRadius;
    depth.uv[3] = depthUv + offsets.uv[3] * depthRadius;
    color.uv[3] = uv + offsets.uv[3] * colorRadius;
    color.uv[1] = uv + offsets.uv[1] * colorRadius;
    color.uv[2] = uv + offsets.uv[2] * colorRadius;

    float4 weights = DepthWeights(depth, 2.0, centerDepth, 2.0);
    float3 sum = WeightedColor(color, limit, weights);
    float3 center = tIn.SampleLevel(LinearClampClamp, uv, 0.0);
    sum += 4.0 * center;
    return sum / (4.0 + dot(weights, 1.0));
}
