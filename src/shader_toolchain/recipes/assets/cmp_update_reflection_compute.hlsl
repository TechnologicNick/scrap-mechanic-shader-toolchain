// SM_BINDINGS_BEGIN
#include "include/reflection_info_abi.hlsl"

struct Bounds
{
    float3 vMin;
    float _padding0;
    float3 vMax;
    float _padding1;
};

StructuredBuffer<Bounds> sbBounds : register(t0);
RWStructuredBuffer<ReflectionProps> sbProps : register(u0);
// SM_BINDINGS_END

float LargestExtent(float3 extent)
{
    return max(max(extent.x, extent.y), extent.z);
}

float SmallestExtent(float3 extent)
{
    return min(min(extent.x, extent.y), extent.z);
}

[numthreads(128, 1, 1)]
void mainCS(uint3 dispatchThreadId : SV_DispatchThreadID)
{
    uint probeIndex = dispatchThreadId.x;
    ReflectionProps source = cb_reflections.vecProbes[probeIndex];
    ReflectionProps output = source;

    if (source.fSlotIndex >= 3.0)
    {
        Bounds bounds = sbBounds[(uint)source.fSlotIndex];
        float3 boundsCenter = (bounds.vMin + bounds.vMax) * 0.5;
        float3 boundsExtents = abs(bounds.vMax - bounds.vMin) * 0.5;
        float largestBoundsExtent = LargestExtent(boundsExtents);
        output.fGpuMargin = largestBoundsExtent * 0.125;
        output.fGpuMarginRcp = rcp(max(0.001, output.fGpuMargin));

        float smallestBoundsExtent = SmallestExtent(boundsExtents);
        output.fGpuEnable = smallestBoundsExtent >= 1.0;
        output.fGiInfinit = LargestExtent(source.vExtents) >= 64.0;
        output.fGiEnable = smallestBoundsExtent >= 2.0;

        // Clip the probe to the scene bounds, retaining its original box below.
        float3 probeExtent = abs(source.vExtents);
        float3 probeMax = source.vPosition + probeExtent;
        float3 probeMin = source.vPosition - probeExtent;
        float3 clippedMax = min(probeMax, bounds.vMax);
        float3 clippedMin = max(probeMin, bounds.vMin);
        output.vPosition = (clippedMin + clippedMax) * 0.5;
        float3 clippedExtents = max(
            2.0, abs(clippedMax - clippedMin) * 0.5
        );
        output.vExtents = clippedExtents;
        output.fParallax = largestBoundsExtent < 32.0
            && SmallestExtent(clippedExtents) < 32.0;

        output.vMin = probeMin;
        output.vMax = probeMax;
        output.vGpuExtents = boundsExtents;
        output.vGpuPosition = boundsCenter;
        output.vGpuMin = bounds.vMin;
        output.vGpuMax = bounds.vMax;
    }
    else
    {
        output.fGpuEnable = 1.0;
    }

    sbProps[probeIndex] = output;
}
