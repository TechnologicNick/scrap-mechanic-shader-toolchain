static const float CASCADE_PACK_SCALE = 65535.0;
static const float2 CASCADE_PERIMETER_OFFSETS[8] = {
    float2(-1, -1), float2(0, -1), float2(1, -1),
    float2(-1,  0),                float2(1,  0),
    float2(-1,  1), float2(0,  1), float2(1,  1)
};

struct CascadeQuad
{
    float3 sample0, sample1, sample2, sample3;
};

struct CascadeContribution
{
    float3 indirect;
    float weight;
};

struct CascadeFilterContext
{
    float3 centerPosition;
    float depthScale;
    float3 normal;
    float rejectionDistance, inverseFalloffDistance;
};

struct CascadeFilterGrid
{
    float2 centerUv, tapSpacing, renderScale, uvLimit, farViewCorner;
};

struct CascadeAccumulator
{
    float3 indirect;
    float weight;
};

float4 GatherCascadeDepth(Texture2D<float2> cascade, SamplerState pointSampler,
                          float2 uv, float depthScale)
{
    float4 depth = cascade.GatherGreen(pointSampler, uv);
    return (depth * depth) * depthScale + 0.1;
}

float MinimumCascadeDepth(float4 depths)
{
    float2 pairs = min(depths.xz, depths.yw);
    return min(pairs.x, pairs.y);
}

float2 CascadeViewRay(float2 uv, float2 farViewCorner)
{
    float2 screen = float2(uv.x, 1.0 - uv.y);
    return farViewCorner * (screen * 2.0 - 1.0);
}

float3 ReconstructCascadeViewPosition(float2 uv, float depth, float2 farViewCorner)
{
    return float3(CascadeViewRay(uv, farViewCorner) * depth, -depth);
}

float3 DecodeCascadeNormal(float2 encoded)
{
    float2 xy = encoded * 2.0 - 1.0;
    float z = 1.0 - abs(xy.x) - abs(xy.y);
    float fold = saturate(-z);
    xy += xy >= 0.0 ? -fold : fold;
    return normalize(float3(xy, z));
}

// The upper six bits hold fourth-root luminance. Two signed square-root
// chroma channels share the remaining ten bits, orange above green.
float3 DecodeCascadeIndirect(uint packedIndirect)
{
    // SM_COVERAGE_CANARY: packed_decode
    float luminance = float((packedIndirect >> 10) & 63) * (1.0 / 63.0);
    luminance *= luminance;
    luminance = 64.0 * (luminance * luminance);

    float2 chroma = float2(packedIndirect & 31, (packedIndirect >> 5) & 31);
    chroma = chroma * (1.0 / 15.0) - 1.0;
    chroma = abs(chroma) * chroma;
    float green = chroma.x;
    float orange = chroma.y;
    float r = (orange * 2.0 + 1.0) - green * 2.0;
    float g = green * 2.0 + 1.0;
    float b = 1.0 + (-(green * 2.0) - orange * 2.0);
    return max(0.0, float3(r, g, b) * luminance);
}

float EncodeCascadeIndirect(float3 indirect)
{
    // SM_COVERAGE_CANARY: packed_encode
    float orange = indirect.r - indirect.b;
    float redBlueMean = orange * 0.5 + indirect.b;
    float green = indirect.g - redBlueMean;
    float luminance = green * 0.5 + redBlueMean;
    float y = sqrt(sqrt(saturate(luminance * (1.0 / 64.0))));

    float2 chroma = float2(orange, green) * rcp(max(0.01, luminance));
    chroma *= rsqrt(max(0.0001, 4.0 * abs(chroma)));
    uint2 codes = uint2(clamp(chroma * 15.0 + 15.5, 0.0, 30.0));
    uint packed = (codes.x << 5) + uint(y * 63.0 + 0.5) * 1024 + codes.y;
    return float(packed) * (1.0 / CASCADE_PACK_SCALE);
}

CascadeQuad DecodeCascadeQuad(uint4 words)
{
    CascadeQuad quad;
    quad.sample0 = DecodeCascadeIndirect(words.x);
    quad.sample1 = DecodeCascadeIndirect(words.y);
    quad.sample2 = DecodeCascadeIndirect(words.z);
    quad.sample3 = DecodeCascadeIndirect(words.w);
    return quad;
}

float3 GatherCascadeCenterIndirect(Texture2D<float2> cascade, SamplerState linearSampler, float2 uv)
{
    float4 encoded = cascade.Gather(linearSampler, uv);
    // The center is summed in W, Z, X, Y order. The perimeter below uses
    // the native Gather order to keep each color paired with its own weight.
    CascadeQuad quad = DecodeCascadeQuad(uint4(encoded.wzxy * CASCADE_PACK_SCALE + 0.5));
    return quad.sample0 + quad.sample1 + quad.sample2 + quad.sample3;
}

float ComputeCascadeRangeScale(float3 indirect, float depth)
{
    float maximum = max(max(indirect.r, indirect.g), indirect.b);
    float compressed = saturate(depth * (1.0 / 12.0)) * 0.19 + 0.8;
    return maximum > 1.0 ? compressed : 1.0;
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
    return (falloff * falloff) * (1.0 - plane * plane) * accepted;
}

CascadeContribution ResolveCascadeContribution(uint4 words, float4 rawWeights)
{
    CascadeQuad quad = DecodeCascadeQuad(words);
    float4 weights = 0.25 * rawWeights;
    CascadeContribution result;
    // SM_COVERAGE_CANARY: cascade_contribution
    result.weight = weights.x + weights.y;
    result.weight += rawWeights.z * 0.25;
    result.weight += rawWeights.w * 0.25;
    result.indirect = quad.sample0 * weights.x;
    result.indirect += quad.sample1 * weights.y;
    result.indirect += quad.sample2 * weights.z;
    result.indirect += quad.sample3 * weights.w;
    return result;
}

CascadeContribution GatherCascadeNeighborhood(
    Texture2D<float2> cascade, SamplerState pointSampler,
    float2 uv, float2 viewRay, CascadeFilterContext context)
{
    float4 encoded = cascade.Gather(pointSampler, uv);
    float4 depth = GatherCascadeDepth(cascade, pointSampler, uv, context.depthScale);
    float4 dx = viewRay.x * depth - context.centerPosition.x;
    float4 dy = viewRay.y * depth - context.centerPosition.y;
    float4 dz = -depth - context.centerPosition.z;
    float4 weights = ComputeCascadeBilateralWeights(dx, dy, dz, context);
    return ResolveCascadeContribution(uint4(encoded * CASCADE_PACK_SCALE + 0.5), weights);
}

void AccumulateCascadeContribution(inout float accumulatedWeight, inout float3 accumulatedIndirect,
                                   CascadeContribution contribution)
{
    // SM_COVERAGE_CANARY: cascade_accumulate
    accumulatedWeight += contribution.weight;
    accumulatedIndirect += contribution.indirect;
}

CascadeAccumulator FilterCascadePerimeter(
    Texture2D<float2> cascade, SamplerState pointSampler,
    CascadeFilterGrid grid, CascadeFilterContext context, float initialWeight, float3 initialIndirect)
{
    CascadeAccumulator result;
    result.weight = initialWeight;
    result.indirect = initialIndirect;
    // SM_COVERAGE_CANARY: cascade_perimeter
    [unroll]
    for (uint tapIndex = 0; tapIndex < 8; ++tapIndex)
    {
        float2 uv = grid.tapSpacing * CASCADE_PERIMETER_OFFSETS[tapIndex] + grid.centerUv;
        float2 sampleUv = min(grid.uvLimit, grid.renderScale * uv);
        float2 ray = CascadeViewRay(uv, grid.farViewCorner);
        CascadeContribution contribution = GatherCascadeNeighborhood(
            cascade, pointSampler, sampleUv, ray, context);
        AccumulateCascadeContribution(result.weight, result.indirect, contribution);
    }
    return result;
}
