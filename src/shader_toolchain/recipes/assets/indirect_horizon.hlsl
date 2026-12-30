#if SM_INDIRECT_AO
static const float AO_PI = 3.14159265;
#if PS_SSAO_QUALITY_LOW || SM_SCREEN_GI
static const int AO_STEPS = 2;
#else
static const int AO_STEPS = 3;
#endif
#if PS_SSAO_QUALITY_LOW
static const float AO_RADIUS_SCALE = 1.0;
#elif PS_SSAO_QUALITY_MEDIUM
static const float AO_RADIUS_SCALE = 2.0;
#else
static const float AO_RADIUS_SCALE = 4.0;
#endif

// Even orthographic variants use perspective positions for the AO grid.
float3 AoViewPosition(float2 uv, uint mip, uint2 dimensions)
{
    float2 unscaled = uv * cb_settings.vInvRenderScale;
    float2 size = float2(dimensions);
    float2 planeUv = SnapToDepthGrid(unscaled, size);
    float encoded = tAoDepth.Load(int3(uint2(uv * size), mip));
    float depth = DecodeAoDepth(encoded);
    return DepthGridPosition(planeUv, depth);
}

float3 HorizonOffset(float2 uv, float3 center, uint mip, uint2 dimensions)
{
    // Keep the original two branches. An early return makes FXC insert a
    // select after the load and changes the rounded result on some GPUs.
    float3 delta;
    if (all(uv <= 1.0) && all(uv >= 0.0))
        delta = AoViewPosition(uv, mip, dimensions) - center;
    else
        delta = float3(0.0, 0.0, -1.0);
    return delta;
}

// Approximate acos on [0, 1] with a linear factor times sqrt(1 - x).
// The exponent adjustment is the pass's fast square root.
float HorizonAngle(float x)
{
    float factor = abs(x) * -0.156583 + 0.5 * AO_PI;
    float root = asfloat((asint(1.0 - abs(x)) >> 1) + 0x1fbd1df5);
    float angle = factor * root;
    return x >= 0.0 ? angle : AO_PI - angle;
}

float IntegrateHorizon(float2 horizon, float angle)
{
    float2 bounds;
    bounds.x = angle + max(-0.5 * AO_PI, -HorizonAngle(horizon.x) - angle);
    bounds.y = angle + min(0.5 * AO_PI, HorizonAngle(horizon.y) - angle);
    float2 width = bounds + bounds;
    float2 integral = width * sin(angle) + (-cos(width - angle) + cos(angle));
    return dot(integral, 0.25);
}

struct HorizonSearch
{
    float3 center;
    float stepSize;
    float invRange;
    uint2 dimensions;
};

float HorizonSlice(IndirectSurface surface, HorizonSearch search, float2 axis, float start)
{
    float2 slope = axis * cb_settings.vFlippedPixelSize;
    float3 planeNormal = normalize(cross(float3(axis, 0.0), -surface.view));
    float3 tangent = cross(-surface.view, planeNormal);
    float3 projected = surface.normal - dot(surface.normal, planeNormal) * planeNormal;
    float weight = max(0.0001, length(projected));
    float alignment = saturate(dot(projected, -surface.view) / weight);
    float angle = -sign(dot(projected, tangent)) * HorizonAngle(alignment);

    float2 horizon = -1.0;
    float2 previous = 0.0;
    [unroll]
    for (int step = 1; step <= AO_STEPS; ++step)
    {
        float2 delta = slope * (start + search.stepSize * step);
        float3 front = HorizonOffset(surface.uv + delta, search.center, surface.mip, search.dimensions);
        float3 back = HorizonOffset(surface.uv - delta, search.center, surface.mip, search.dimensions);
        float2 distances = float2(length(front), length(back));
        float2 inverse = rcp(max(0.0001, distances));
        float2 falloff = distances * search.invRange;
        float2 heights = float2(dot(front, -surface.view), dot(back, -surface.view));
        float2 cosines = heights * inverse;
        previous = step == 1 ? cosines : lerp(previous, cosines, 0.25);
        float2 faded = lerp(previous, -1.0, falloff);
        horizon = max(horizon, faded);
    }
    return weight * IntegrateHorizon(min(1.0, horizon), angle);
}

float HorizonVisibility(inout IndirectSurface surface, float spread)
{
    // Reuse the horizon sample phase for shadow and GI jitter when AO runs.
    float noise = abs(surface.noise);
    surface.jitter = noise + noise;
    HorizonSearch search;
    search.dimensions = cb_settings.vuSize >> surface.mip;
    float depthFade = surface.depthFade;
    float3 settings = cb_settings.vStart + cb_settings.vAdd * depthFade;
    float radius = settings.x * AO_RADIUS_SCALE;
    float projectedRadius = radius * cb_settings.fProjectionScale;
#if !ORTHO
    projectedRadius /= max(0.01, surface.depth);
#endif
    search.stepSize = max(3.0, (projectedRadius / AO_STEPS) * clamp(spread, 0.5, 1.5));
#if PS_ULTRA
    search.stepSize *= 0.5;
#endif
    search.invRange = rcp(radius * settings.z);

    search.center = AoViewPosition(surface.uv, 0, cb_settings.vuSize) + surface.normal * 0.03;
    float start = saturate(surface.depth * 0.25 - 1.0) * search.stepSize;
#if PS_ULTRA
    float random = surface.jitter;
#else
    float random = noise;
#endif
    float jitter = random * saturate(search.stepSize - 4.0);
    float visibility = 0.0;
    [unroll]
    for (int slice = 0; slice < 4; ++slice)
    {
        float angle = (AO_PI / 3.0) * slice;
        float2 axis = float2(sin(angle), cos(angle));
        float phase = (slice & 1) * 0.5 + slice * 0.25;
        float offset = start + (frac(jitter + phase) * search.stepSize) * 0.8;
        visibility += HorizonSlice(surface, search, axis, offset);
    }
    float occlusion = 1.0 - visibility * 0.25;
    float faded = 1.0 - occlusion * (1.0 - depthFade * depthFade);
    return pow(abs(faded), settings.y);
}
#endif
