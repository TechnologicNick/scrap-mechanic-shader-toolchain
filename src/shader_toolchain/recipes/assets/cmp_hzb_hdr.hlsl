// SM_BINDINGS_BEGIN
#include "include/post_fxaa_abi.hlsl"

cbuffer cb : register(b0)
{
    uint2 cb_vuMaxPixel : packoffset(c0);
    uint2 cb_vuPrevMaxPixel : packoffset(c0.z);
    uint cb_uDispatchCount : packoffset(c1);
    float3 _cbPadding : packoffset(c1.y);
}

#if SHADOW_FEEDBACK
cbuffer Cluster : register(b1)
{
    struct ClusterProperties
    {
        uint uVoxelCount;
        uint uClusterSliceSize;
        float fClusterRange;
        float fClusterNearBias;
        uint uClusterWidth;
        uint uClusterDepthLights;
        uint uAmbient;
        uint uAmbient_Point;
        uint uAmbient_Point_Spot;
        uint uReflections;
        float fClusterMaxFarReflections;
        float fClusterMaxFarTotal;
        float3 vRcpVoxelDims;
        float fRcpClusterRange;
        float3 vVoxelDims;
        float fClusterNear;
        float2 vViewCorner;
        float2 vShadowAtlasDims;
        float2 vShadowAtlasPixelSize;
        float fClusterMaxFarLights;
        float fShadowAtlasAspect;
        uint uSSMask;
        float3 _padding;
    } cb_cluster : packoffset(c0);
}

cbuffer FeedbackProps : register(b2)
{
    struct SpotFeedbackProperties
    {
        float3 vPosition;
        float fRcpRange;
        float3 vForward;
        uint uEnabled;
        float fCutoffOffset;
        float fCutoffScale;
        float2 _padding;
        float4x4 xClip;
    } cb_arrSpot[255] : packoffset(c0);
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

groupshared float sharedDepth[256];
#if HDR
groupshared float3 sharedColor[256];
groupshared float sharedMinimum[256];
groupshared float sharedMaximum[256];
#endif

float ViewDepth(float hardwareDepth)
{
#if ORTHO
    return (1.0 - hardwareDepth) * cb_vInverseCameraRange.y
        + cb_vNearFarViewCorner.x;
#else
    return cb_xViewToProjection._m23
        / (cb_xViewToProjection._m22 + hardwareDepth);
#endif
}

float EncodeAoDepth(float depth)
{
    return sqrt(saturate((depth - 0.1) * (1.0 / 499.9)));
}

float4 LoadDepthQuad(uint2 basePixel)
{
    uint2 p00 = min(basePixel, cb_vuMaxPixel);
    uint2 p10 = min(basePixel + uint2(1, 0), cb_vuMaxPixel);
    uint2 p01 = min(basePixel + uint2(0, 1), cb_vuMaxPixel);
    uint2 p11 = min(basePixel + uint2(1, 1), cb_vuMaxPixel);
    float4 depth = float4(
        ViewDepth(tDepthIn.Load(int3(p00, 0))),
        ViewDepth(tDepthIn.Load(int3(p10, 0))),
        ViewDepth(tDepthIn.Load(int3(p01, 0))),
        ViewDepth(tDepthIn.Load(int3(p11, 0))));
#if DEPTH_EXPORT
    float4 exported = float4(
        tDepthExport.Load(int3(p00, 0)),
        tDepthExport.Load(int3(p10, 0)),
        tDepthExport.Load(int3(p01, 0)),
        tDepthExport.Load(int3(p11, 0)));
    exported = exported * exported * 99.9 + 0.1;
    exported = exported >= 100.0 ? 3.402823466e+38 : exported;
    depth = min(depth, exported);
#endif
    return depth;
}

#if HDR
float MinChannel(float3 v)
{
    return min(min(v.x, v.y), v.z);
}

float MaxChannel(float3 v)
{
    return max(max(v.x, v.y), v.z);
}

void LoadColorSummary(
    uint2 basePixel, out float3 average, out float minimum, out float maximum)
{
    uint2 p00 = min(basePixel, cb_vuPrevMaxPixel);
    uint2 p10 = min(basePixel + uint2(1, 0), cb_vuPrevMaxPixel);
    uint2 p01 = min(basePixel + uint2(0, 1), cb_vuPrevMaxPixel);
    uint2 p11 = min(basePixel + uint2(1, 1), cb_vuPrevMaxPixel);
    float3 a = tColorIn.Load(int3(p00, 0));
    float3 b = tColorIn.Load(int3(p10, 0));
    float3 c = tColorIn.Load(int3(p01, 0));
    float3 d = tColorIn.Load(int3(p11, 0));
    average = (a + b + c + d) * 0.25;
    minimum = min(min(MinChannel(a), MinChannel(b)), min(MinChannel(c), MinChannel(d)));
    maximum = max(max(MaxChannel(a), MaxChannel(b)), max(MaxChannel(c), MaxChannel(d)));
}

void ReduceColor(uint4 q)
{
    sharedColor[q.x] = (sharedColor[q.x] + sharedColor[q.y]
        + sharedColor[q.z] + sharedColor[q.w]) * 0.25;
    sharedMinimum[q.x] = min(
        min(sharedMinimum[q.x], sharedMinimum[q.y]),
        min(sharedMinimum[q.z], sharedMinimum[q.w]));
    sharedMaximum[q.x] = max(
        max(sharedMaximum[q.x], sharedMaximum[q.y]),
        max(sharedMaximum[q.z], sharedMaximum[q.w]));
}

// Each contributing lane summarizes a 16x16 patch. These eight counters
// are consumed by cmp_auto_hdr in a separate dispatch.
void WriteHdrFeedback(uint4 q)
{
    float depthSum = sharedDepth[q.x] + sharedDepth[q.y]
        + sharedDepth[q.z] + sharedDepth[q.w];
    InterlockedMax(sbFeedback[7], (uint)(saturate(depthSum * (0.25 / 800.0)) * 255.0));

    float3 colorSum = sharedColor[q.x] + sharedColor[q.y]
        + sharedColor[q.z] + sharedColor[q.w];
    float3 colorAverage = colorSum * 0.25;
    InterlockedAdd(sbFeedback[0], (uint)(colorSum.x * 63.75));
    InterlockedAdd(sbFeedback[1], (uint)(colorSum.y * 63.75));
    InterlockedAdd(sbFeedback[2], (uint)(colorSum.z * 63.75));
    float minimum = min(
        min(sharedMinimum[q.x], sharedMinimum[q.y]),
        min(sharedMinimum[q.z], sharedMinimum[q.w]));
    float maximum = max(
        max(sharedMaximum[q.x], sharedMaximum[q.y]),
        max(sharedMaximum[q.z], sharedMaximum[q.w]));
    InterlockedAdd(sbFeedback[3], (uint)(minimum * 255.0));
    InterlockedAdd(sbFeedback[4], (uint)(maximum * 255.0));
    if (dot(colorAverage, 1.0 / 3.0) <= 0.1)
        InterlockedAdd(sbFeedback[5], 1);
    if (maximum >= 0.75)
        InterlockedAdd(sbFeedback[6], 1);
}
#endif

float MaxDepth(uint4 q)
{
    float top = max(sharedDepth[q.x], sharedDepth[q.y]);
    return max(max(top, sharedDepth[q.z]), sharedDepth[q.w]);
}

#if SHADOW_FEEDBACK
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

    float reducedDepth = max(max(depth.x, depth.y), max(depth.z, depth.w));
    // Each AO level samples the top-left child before the max reduction.
    tAoDepth0[dispatchThread.xy] = EncodeAoDepth(depth.x);
    tDepthOut1[dispatchThread.xy] = reducedDepth;

    uint index = thread.y * 16 + thread.x;
    sharedDepth[index] = reducedDepth;
#if HDR
    float3 average;
    float minimum;
    float maximum;
    LoadColorSummary(basePixel, average, minimum, maximum);
    sharedColor[index] = average;
    sharedMinimum[index] = minimum;
    sharedMaximum[index] = maximum;
#endif
    GroupMemoryBarrierWithGroupSync();

    if ((thread.x & 1) == 0 && (thread.y & 1) == 0)
    {
        tAoDepth1[dispatchThread.xy >> 1] = EncodeAoDepth(reducedDepth);
        uint4 q = TileQuad(thread.xy, 16, 1);
        reducedDepth = MaxDepth(q);
        tDepthOut2[dispatchThread.xy >> 1] = reducedDepth;
        sharedDepth[index] = reducedDepth;
#if HDR
        ReduceColor(q);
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
        uint4 q = TileQuad(thread.xy, 16, 2);
        reducedDepth = MaxDepth(q);
        tDepthOut3[dispatchThread.xy >> 2] = reducedDepth;
#if HDR
        sharedDepth[index] = reducedDepth;
        ReduceColor(q);
#endif
    }
#if HDR
    GroupMemoryBarrierWithGroupSync();
    if ((thread.x & 7) == 0 && (thread.y & 7) == 0)
    {
        WriteHdrFeedback(TileQuad(thread.xy, 16, 4));
    }
#endif
}
