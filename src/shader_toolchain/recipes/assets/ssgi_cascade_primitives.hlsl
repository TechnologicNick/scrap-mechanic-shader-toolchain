struct CascadeFilterContext
{
    float3 centerPosition;
    float3 normal;
    float rejectionDistance, inverseFalloffDistance;
};

struct CascadeAccumulator
{
    float3 indirect;
    float weight;
};

float4 GatherCascadeDepth(Texture2D<float2> cascade, float2 uv)
{
    float4 depth = cascade.GatherGreen(PointClampClamp, uv);
    return DecodeCascadeDepthQuad(depth, cb_hdr.fMaxDepth);
}

float MinimumCascadeDepth(float4 depths)
{
    float2 pairs = min(depths.xz, depths.yw);
    return min(pairs.x, pairs.y);
}

float2 CascadeViewRay(float2 uv)
{
    float2 screen = float2(uv.x, 1.0 - uv.y);
    return cb_vNearFarViewCorner.zw * (screen * 2.0 - 1.0);
}

float3 GatherCascadeCenterIndirect(Texture2D<float2> cascade, float2 uv)
{
    return DecodeCascadeCenterIndirect(cascade.Gather(LinearClampClamp, uv));
}

float ComputeCascadeRangeScale(float3 indirect, float depth)
{
    float maximum = max(max(indirect.r, indirect.g), indirect.b);
    bool bright = maximum > 1.0;
    float compressed = saturate(depth * (1.0 / 12.0)) * 0.19 + 0.8;
    return bright ? compressed : 1.0;
}

// Each lane represents a neighbor. Reject distant samples, then attenuate
// neighbors whose direction is oblique to the surface normal.
float4 ComputeCascadeBilateralWeights(float4 dx, float4 dy, float4 dz, CascadeFilterContext context)
{
    // SM_COVERAGE_CANARY: bilateral_weights
    float4 distance = sqrt((dx * dx + dy * dy) + dz * dz);
    float4 accepted = distance <= context.rejectionDistance ? 1.0 : 0.0;
    float4 inverse = rcp(max(0.001, distance));
    float4 facing = (dx * inverse) * context.normal.x + (dy * inverse) * context.normal.y;
    facing += (dz * inverse) * context.normal.z;
    float4 plane = 1.0 - saturate(facing);
    float4 falloff = 1.0 - min(1.0, distance * context.inverseFalloffDistance);
    return (1.0 - plane * plane) * (falloff * falloff) * accepted;
}

float3 ResolveCascadeContribution(CascadeQuad quad, float4 weights)
{
    // SM_COVERAGE_CANARY: cascade_contribution
    float3 color = quad.sample0 * weights.x;
    color += quad.sample1 * weights.y;
    color += quad.sample2 * weights.z;
    color += quad.sample3 * weights.w;
    return color;
}

void AccumulateCascadeContribution(
    float4 encoded, float4 rawWeights, inout CascadeAccumulator result)
{
    // SM_COVERAGE_CANARY: cascade_accumulate
    CascadeQuad quad = DecodeCascadeQuad(uint4(encoded * CASCADE_PACK_SCALE + 0.5));
    float4 weights = 0.25 * rawWeights;
    float weight = weights.x + weights.y;
    weight += rawWeights.z * 0.25;
    weight += rawWeights.w * 0.25;
    result.weight += weight;
    result.indirect += ResolveCascadeContribution(quad, weights);
}

void GatherCascadeNeighborhood(
    float2 viewUv, CascadeFilterContext context, inout CascadeAccumulator result)
{
    float2 uv = min(cb_vUvLimitMipDown, cb_vRenderScale * viewUv);
    float4 encoded = tSsgi.Gather(PointClampClamp, uv);
    float4 depth = GatherCascadeDepth(tSsgi, uv);
    float2 ray = CascadeViewRay(viewUv);
    float4 dx = ray.x * depth - context.centerPosition.x;
    float4 dy = ray.y * depth - context.centerPosition.y;
    float4 dz = -depth - context.centerPosition.z;
    float4 weights = ComputeCascadeBilateralWeights(dx, dy, dz, context);
    AccumulateCascadeContribution(encoded, weights, result);
}

CascadeAccumulator FilterCascadePerimeter(
    float2 centerUv, float2 spacing, CascadeFilterContext context,
    float initialWeight, float3 initialIndirect)
{
    CascadeAccumulator result;
    result.weight = initialWeight;
    result.indirect = initialIndirect;
    // SM_COVERAGE_CANARY: cascade_perimeter
    [unroll] for (uint tap = 0; tap < 8; ++tap)
    {
        float2 uv = spacing * NEIGHBOR_OFFSETS[tap] + centerUv;
        GatherCascadeNeighborhood(uv, context, result);
    }
    return result;
}
