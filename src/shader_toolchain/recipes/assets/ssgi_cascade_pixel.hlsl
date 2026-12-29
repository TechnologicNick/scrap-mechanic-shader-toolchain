// RG carries a packed 6:5:5 YCoCg radiance word and square-root depth.
// Camera rays use the unscaled UV even when the render target is smaller.
#if !PS_DOWN_RES && !PS_FINAL
#define SM_PARENT_UPSCALE 1
#endif

float2 mainPS(float4 position : SV_Position, float2 uv : UV0,
              float2 viewUv : UNSCALED_UV0) : SV_Target0
{
    const float nearDepth = 0.1;
    float depthScale = cb_hdr.fMaxDepth - nearDepth;
#if PS_FINAL
    // SM_COVERAGE_CANARY: final_resolve
    float depth = tHzb.SampleLevel(PointClampClamp_s, uv, 2);
#elif PS_DOWN_RES
    // SM_COVERAGE_CANARY: downsample
    float4 taps = GatherCascadeDepth(tSsgi, PointClampClamp_s, uv, depthScale);
    float depth = MinimumCascadeDepth(taps);
#else
    // SM_COVERAGE_CANARY: parent_upscale
    float4 parent = GatherCascadeDepth(tSsgiUp, PointClampClamp_s, uv, depthScale);
    float depth = MinimumCascadeDepth(parent);
#endif
    if (depth > 800.0)
    {
        // SM_COVERAGE_CANARY: far_depth_exit
        return float2(495.0 / 65535.0, 1.0);
    }

    float depthSquared = depth * depth;
#if SM_PARENT_UPSCALE
    // A depth discontinuity reduces the weight of the coarser cascade.
    float3 center = 0.25 * GatherCascadeCenterIndirect(tSsgiUp, LinearClampClamp_s, uv);
    float2 limits = clamp(0.25 * depthSquared, float2(2, 2), float2(6, 10));
    float spread = abs(depth - dot(parent, 0.25));
    float confidence = 1.0 - min(1.0, spread / limits.x);
    float centerWeight = (confidence * limits.y) * 0.5;
    float3 centerContribution = center * centerWeight;
#else
    float3 center = GatherCascadeCenterIndirect(tSsgi, LinearClampClamp_s, uv);
#if PS_FINAL
    float centerWeight = 0.01;
    float3 centerContribution = center * 0.0025;
#else
    float centerWeight = 1.0;
    float3 centerContribution = center * 0.25;
#endif
#endif

    float3 viewPosition = ReconstructCascadeViewPosition(viewUv, depth, cb_vNearFarViewCorner.zw);
#if PS_FIRST || PS_FINAL
    float3 normal = DecodeCascadeNormal(tNormal.SampleLevel(PointClampClamp_s, uv, 0));
#else
    float3 normal = -normalize(viewPosition);
#endif
    float bias = clamp(0.0125 * depthSquared, 0.1, 2.0);
    float radius = clamp(0.25 * depthSquared, 1.0, 12.0);
    CascadeFilterContext context = {
        viewPosition - normal * bias, depthScale, normal, radius, rcp(radius)
    };

#if PS_FIRST
    float2 spacing = cb_vContainerPixelSize * 8.0;
#elif PS_DOWN_RES
    float levelScale = (float(cb_uLevel) * -0.3 + 2.5) * 4.0;
    float2 spacing = (cb_vContainerPixelSize + cb_vContainerPixelSize) * levelScale;
#else
    float2 spacing = cb_vContainerPixelSize * 2.0;
#endif
    CascadeFilterGrid grid = {
        viewUv, spacing, cb_vRenderScale, cb_vUvLimitMipDown, cb_vNearFarViewCorner.zw
    };
    CascadeAccumulator filtered = FilterCascadePerimeter(
        tSsgi, PointClampClamp_s, grid, context, centerWeight, centerContribution);

#if SM_PARENT_UPSCALE
    float3 indirect = filtered.indirect / max(0.001, filtered.weight);
    indirect *= ComputeCascadeRangeScale(indirect, depth);
#else
    float3 indirect = filtered.indirect / filtered.weight;
#endif
    float encodedDepth = sqrt(saturate((depth - nearDepth) / depthScale));
    return float2(EncodeCascadeIndirect(indirect), encodedDepth);
}
