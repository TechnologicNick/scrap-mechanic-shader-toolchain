// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"

struct BoundsFeedbackBuffer
{
    float3 minimum;
    float minimumPadding;
    float3 maximum;
    float maximumPadding;
};

cbuffer CB_INDEX : register(b0)
{
    struct
    {
        uint uIndex;
        float3 _vPadding;
    } cb_index;
}

Texture2D<float> depthTexture : register(t0);
RWStructuredBuffer<BoundsFeedbackBuffer> bounds : register(u0);
#if defined(CS_Y_NEG_5)
RWStructuredBuffer<BoundsFeedbackBuffer> stagedBounds : register(u1);
#endif
// SM_BINDINGS_END

#include "include/compute_tile.hlsl"

groupshared float tileExtrema[1024];

float ReconstructAxisExtent(uint2 pixel)
{
    float encodedDepth = depthTexture.Load(uint3(pixel, 0));
    float viewDepth = cb_xViewToProjection._m23
        / (cb_xViewToProjection._m22 + encodedDepth);
    float2 uv = float2(pixel) / 128.0;
    uv.y = 1.0 - uv.y;
    float2 screen = uv * 2.0 - 1.0;
    float2 viewPosition = cb_vNearFarViewCorner.zw * screen * viewDepth;
#if defined(CS_X_0) || defined(CS_X_NEG_1)
    float3 axis = viewToWorld._m00_m01_m02;
#elif defined(CS_Y_4) || defined(CS_Y_NEG_5)
    float3 axis = viewToWorld._m10_m11_m12;
#else
    float3 axis = viewToWorld._m20_m21_m22;
#endif
    float worldAxis = axis.x * viewPosition.x + axis.y * viewPosition.y;
    worldAxis = mad(axis.z, -viewDepth, worldAxis);
    float extent = min(64.0, abs(worldAxis));
    return encodedDepth == 0.0 ? 0.0 : extent;
}

float4 GatherExtents(uint2 cell, uint stride)
{
    uint4 children = TileQuad(cell, 32, stride);
    return float4(
        tileExtrema[children.x], tileExtrema[children.y],
        tileExtrema[children.z], tileExtrema[children.w]);
}

float AverageFour(float4 v)
{
    return (v.x + v.y + v.z + v.w) * 0.25;
}

[numthreads(32, 32, 1)]
void mainCS(
    uint3 dispatchThread : SV_DispatchThreadID,
    uint3 groupThread : SV_GroupThreadID)
{
    // One 32x32 group covers a complete 128x128 face.
    uint2 tileOrigin = uint2(float2(dispatchThread.xy) * 4.0);
    float localMaximum = 0.5;
    [loop]
    for (uint x = 0; x < 4; ++x)
    {
        [loop]
        for (uint y = 0; y < 4; ++y)
        {
            float extent = ReconstructAxisExtent(tileOrigin + uint2(x, y));
            localMaximum = max(localMaximum, extent);
        }
    }

    uint sharedIndex = groupThread.y * 32 + groupThread.x;
    tileExtrema[sharedIndex] = localMaximum;
    GroupMemoryBarrierWithGroupSync();

    // Average maxima over 8x8 patches, limiting the influence of a single outlier.
    if (all((groupThread.xy & 1) == 0))
    {
        float4 v = GatherExtents(groupThread.xy, 1);
        tileExtrema[sharedIndex] = max(max(max(v.x, v.y), v.z), v.w);
    }
    GroupMemoryBarrierWithGroupSync();

    [unroll]
    for (uint stride = 2; stride <= 8; stride *= 2)
    {
        if (all((groupThread.xy & (stride * 2 - 1)) == 0))
            tileExtrema[sharedIndex] = AverageFour(GatherExtents(groupThread.xy, stride));
        GroupMemoryBarrierWithGroupSync();
    }

    if (all(groupThread.xy == 0))
    {
        float extent = AverageFour(GatherExtents(groupThread.xy, 16));
#if defined(CS_X_0)
        bounds[cb_index.uIndex].maximum.x = extent;
#elif defined(CS_X_NEG_1)
        bounds[cb_index.uIndex].minimum.x = extent;
#elif defined(CS_Z_2)
        bounds[cb_index.uIndex].maximum.z = extent;
#elif defined(CS_Z_NEG_3)
        bounds[cb_index.uIndex].minimum.z = extent;
#elif defined(CS_Y_4)
        bounds[cb_index.uIndex].maximum.y = extent;
#else
        bounds[cb_index.uIndex].minimum.y = extent;
        float3 origin = viewToWorld._m03_m13_m23;
        float3 worldMin = origin - bounds[cb_index.uIndex].minimum;
        float3 worldMax = origin + bounds[cb_index.uIndex].maximum;
        stagedBounds[cb_index.uIndex].minimum = worldMin;
        stagedBounds[cb_index.uIndex].maximum = worldMax;
#endif
    }
}
