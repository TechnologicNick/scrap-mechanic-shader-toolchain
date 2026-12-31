// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"

#include "include/compute_feedback_abi.hlsl"

#if SHADOW_FEEDBACK
#include "include/cluster_abi.hlsl"

cbuffer FeedbackProps : register(b2)
{
    struct FeedbackSpotLightProps
    {
        float3 vPosition;
        float fRcpRange;
        float3 vForward;
        uint uEnabled;
        float fCutoffOffset;
        float fCutoffScale;
        float2 __padd1;
        float4x4 xClip;
    } cb_arrSpot[255];
}
#endif

Texture2D<float> tDepthIn : register(t0);
#if HDR
Texture2D<float3> tColorIn : register(t1);
#endif
#if DEPTH_EXPORT
Texture2D<float> tDepthExport : register(t2);
#endif
#if SHADOW_FEEDBACK
StructuredBuffer<uint> sbVoxelLightIds : register(t3);
#endif

RWTexture2D<float> tDepthOut0 : register(u0);
RWTexture2D<float> tDepthOut1 : register(u1);
RWTexture2D<float> tDepthOut2 : register(u2);
RWTexture2D<float> tDepthOut3 : register(u3);
RWTexture2D<float> tAoDepth0 : register(u4);
RWTexture2D<float> tAoDepth1 : register(u5);
RWTexture2D<float> tAoDepth2 : register(u6);
#if HDR || SHADOW_FEEDBACK
RWStructuredBuffer<uint> sbFeedback : register(u7);
#endif
// SM_BINDINGS_END

#include "include/compute_tile.hlsl"
#include "include/ao_depth.hlsl"

groupshared float sharedDepth[256];
#if HDR
groupshared float3 sharedColor[256];
groupshared float sharedMinimum[256];
groupshared float sharedMaximum[256];
#endif

float4 ViewDepth(float4 hardwareDepth)
{
#if ORTHO
    return (1.0 - hardwareDepth) * cb_vInverseCameraRange.y
        + cb_vNearFarViewCorner.x;
#else
    return cb_xViewToProjection._m23
        / (cb_xViewToProjection._m22 + hardwareDepth);
#endif
}

float4 ReadDepthQuad(Texture2D<float> source, uint2 basePixel)
{
    return float4(
        source.Load(int3(min(basePixel, cb_vuMaxPixel), 0)),
        source.Load(int3(min(basePixel + uint2(1, 0), cb_vuMaxPixel), 0)),
        source.Load(int3(min(basePixel + uint2(0, 1), cb_vuMaxPixel), 0)),
        source.Load(int3(min(basePixel + uint2(1, 1), cb_vuMaxPixel), 0)));
}

float4 LoadDepthQuad(uint2 basePixel)
{
    float4 depth = ViewDepth(ReadDepthQuad(tDepthIn, basePixel));
#if DEPTH_EXPORT
    float4 exported = ReadDepthQuad(tDepthExport, basePixel);
    exported = exported * exported * 99.9 + 0.1;
    exported = exported >= 100.0 ? 3.402823466e+38 : exported;
    depth = min(depth, exported);
#endif
    return depth;
}

float ReadTileDepth(uint x, uint y)
{
    return sharedDepth[y * 16 + x];
}

float MaxOfFour(float4 v)
{
    return max(max(v.x, v.y), max(v.z, v.w));
}

#if HDR
float MinOfFour(float4 v)
{
    return min(min(v.x, v.y), min(v.z, v.w));
}

float MinChannel(float3 v)
{
    return min(min(v.x, v.y), v.z);
}

float MaxChannel(float3 v)
{
    return max(max(v.x, v.y), v.z);
}

struct ColorQuad
{
    float3 topLeft, topRight, bottomLeft, bottomRight;
};

struct ColorSummary
{
    float3 average;
    float minimum;
    float maximum;
};

float3 LoadColor(uint2 pixel)
{
    return tColorIn.Load(int3(min(pixel, cb_vuPrevMaxPixel), 0));
}

ColorQuad LoadColorQuad(uint2 pixel)
{
    ColorQuad q;
    q.topLeft = LoadColor(pixel);
    q.topRight = LoadColor(pixel + uint2(1, 0));
    q.bottomLeft = LoadColor(pixel + uint2(0, 1));
    q.bottomRight = LoadColor(pixel + uint2(1, 1));
    return q;
}

ColorSummary SummarizeColor(ColorQuad q)
{
    ColorSummary result;
    result.average = (q.topLeft + q.topRight + q.bottomLeft + q.bottomRight) * 0.25;
    float4 low = float4(
        MinChannel(q.topLeft), MinChannel(q.topRight),
        MinChannel(q.bottomLeft), MinChannel(q.bottomRight));
    result.minimum = MinOfFour(low);
    float4 high = float4(
        MaxChannel(q.topLeft), MaxChannel(q.topRight),
        MaxChannel(q.bottomLeft), MaxChannel(q.bottomRight));
    result.maximum = MaxOfFour(high);
    return result;
}

float3 TileColorSum(uint4 q)
{
    float3 a = sharedColor[q.x];
    float3 b = sharedColor[q.y];
    float3 c = sharedColor[q.z];
    float3 d = sharedColor[q.w];
    return a + b + c + d;
}

float TileMinimum(uint4 q)
{
    float4 taps = float4(
        sharedMinimum[q.x], sharedMinimum[q.y],
        sharedMinimum[q.z], sharedMinimum[q.w]);
    return MinOfFour(taps);
}

float TileMaximum(uint4 q)
{
    float4 taps = float4(
        sharedMaximum[q.x], sharedMaximum[q.y],
        sharedMaximum[q.z], sharedMaximum[q.w]);
    return MaxOfFour(taps);
}

void ReduceColor(uint4 q)
{
    sharedColor[q.x] = TileColorSum(q) * 0.25;
    sharedMinimum[q.x] = TileMinimum(q);
    sharedMaximum[q.x] = TileMaximum(q);
}

// Each contributing lane summarizes a 16x16 patch. These eight counters
// are consumed by cmp_auto_hdr in a separate dispatch.
void WriteHdrFeedback(uint2 cell)
{
    float depthSum = ReadTileDepth(cell.x, cell.y) + ReadTileDepth(cell.x + 4, cell.y)
        + ReadTileDepth(cell.x, cell.y + 4) + ReadTileDepth(cell.x + 4, cell.y + 4);
    InterlockedMax(sbFeedback[7], (uint)(saturate(depthSum * (0.25 / 800.0)) * 255.0));

    uint4 q = TileQuad(cell, 16, 4);
    float3 colorSum = TileColorSum(q);
    float3 colorAverage = colorSum * 0.25;
    InterlockedAdd(sbFeedback[0], (uint)(colorSum.x * 63.75));
    InterlockedAdd(sbFeedback[1], (uint)(colorSum.y * 63.75));
    InterlockedAdd(sbFeedback[2], (uint)(colorSum.z * 63.75));
    float minimum = TileMinimum(q);
    InterlockedAdd(sbFeedback[3], (uint)(minimum * 255.0));
    float maximum = TileMaximum(q);
    InterlockedAdd(sbFeedback[4], (uint)(maximum * 255.0));
    if (dot(colorAverage, 1.0 / 3.0) <= 0.1)
        InterlockedAdd(sbFeedback[5], 1);
    if (maximum >= 0.75)
        InterlockedAdd(sbFeedback[6], 1);
}
#endif

float MaxDepth(uint2 cell, uint stride)
{
    float depth = ReadTileDepth(cell.x, cell.y);
    depth = max(depth, ReadTileDepth(cell.x + stride, cell.y));
    depth = max(depth, ReadTileDepth(cell.x, cell.y + stride));
    depth = max(depth, ReadTileDepth(cell.x + stride, cell.y + stride));
    return depth;
}

#if SHADOW_FEEDBACK
#include "include/cluster_bits.hlsl"
#include "include/material_cluster.hlsl"
#include "include/view_position.hlsl"
#include "include/cmp_hzb_shadow.hlsl"
#endif

[numthreads(16, 16, 1)]
void mainCS(
    uint3 thread : SV_GroupThreadID,
    uint3 dispatchThread : SV_DispatchThreadID)
{
    uint2 basePixel = uint2(float2(dispatchThread.xy) * 2.0);
    float4 depth = LoadDepthQuad(basePixel);
    tDepthOut0[basePixel] = depth.x;
    tDepthOut0[basePixel + uint2(1, 0)] = depth.y;
    tDepthOut0[basePixel + uint2(0, 1)] = depth.z;
    tDepthOut0[basePixel + uint2(1, 1)] = depth.w;

#if HDR
    ColorQuad color = LoadColorQuad(basePixel);
#endif
    float reducedDepth = MaxOfFour(depth);
#if HDR
    ColorSummary summary = SummarizeColor(color);
#endif
    // Each AO level samples the top-left child before the max reduction.
    tAoDepth0[dispatchThread.xy] = EncodeAoDepth(depth.x);
    tDepthOut1[dispatchThread.xy] = reducedDepth;

    uint index = thread.y * 16 + thread.x;
    sharedDepth[index] = reducedDepth;
#if HDR
    sharedColor[index] = summary.average;
    sharedMinimum[index] = summary.minimum;
    sharedMaximum[index] = summary.maximum;
#endif
    GroupMemoryBarrierWithGroupSync();

    if ((thread.x & 1) == 0 && (thread.y & 1) == 0)
    {
        tAoDepth1[dispatchThread.xy >> 1] = EncodeAoDepth(reducedDepth);
        reducedDepth = MaxDepth(thread.xy, 1);
        tDepthOut2[dispatchThread.xy >> 1] = reducedDepth;
        sharedDepth[index] = reducedDepth;
#if HDR
        ReduceColor(TileQuad(thread.xy, 16, 1));
#endif
    }
    GroupMemoryBarrierWithGroupSync();

    if ((thread.x & 3) == 0 && (thread.y & 3) == 0)
    {
#if SHADOW_FEEDBACK
        if (depth.x < cb_cluster.fClusterMaxFarLights)
            ShadowFeedback(basePixel, depth.xz);
#endif
        tAoDepth2[dispatchThread.xy >> 2] = EncodeAoDepth(reducedDepth);
        reducedDepth = MaxDepth(thread.xy, 2);
        tDepthOut3[dispatchThread.xy >> 2] = reducedDepth;
#if HDR
        sharedDepth[index] = reducedDepth;
        ReduceColor(TileQuad(thread.xy, 16, 2));
#endif
    }
#if HDR
    GroupMemoryBarrierWithGroupSync();
    if ((thread.x & 7) == 0 && (thread.y & 7) == 0)
    {
        WriteHdrFeedback(thread.xy);
    }
#endif
}
