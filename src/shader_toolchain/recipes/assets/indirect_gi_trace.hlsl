#if SM_SCREEN_GI
struct GiSearch
{
    float3 direction;
    float cutoff;
    float invSpread;
    float3 origin;
    uint mip;
    uint2 gridSize;
    float threshold;
    float thickness;
    float minDistance;
    float maxDistance;
    float invRange;
    float blur;
    float spacing;
    float radialJitter;
    float angularJitter;
    float farLimit;
    float edgeFade;
    float facing4;
    float falloff;
    float4 rayStep;
    float4 cursor;
};

uint SelectGiMip(IndirectSurface surface, float shiny)
{
    float jump = RelativeDepthJump(surface.uv, surface.depth);
    float rough = 1.0 - Square(shiny);
#if PS_CASCADE
    const uint maxMip = 4;
#elif PS_ULTRA
    const uint maxMip = 2;
#else
    const uint maxMip = 1;
#endif
#if PS_ULTRA
    float scale = (rough * cb_f720To4K) * 4.0;
#elif SM_INDIRECT_AO || PS_SSS_COUNT
    float scale = rough * (cb_f720To4K + cb_f720To4K);
#else
    float scale = dot(cb_f720To4K.xx, rough.xx);
#endif
    return min(maxMip, (uint)ceil(scale * (jump * -4.0 + 4.0)));
}

// Project the ray into screen space, clipped by the nearest screen edge.
// XY are scaled UVs, Z is reciprocal depth, W is the hit-cache distance.
float4 ProjectGiStep(IndirectSurface surface, float3 direction, float shiny)
{
    float3 p = surface.position;
    float2 slope = (p.xy * direction.z - p.z * direction.xy) * cb_vViewToScreenScale;
    float inverse = rcp(max(0.001, length(slope)));
    float2 ray = slope * inverse;
    float2 scaled = ray * cb_settings.vRenderScale;
    float2 divisor = sign(scaled) * max(0.01, abs(scaled));
    float2 edge = float2(ray >= 0.0) * cb_settings.vRenderScale;
    float2 toEdge = (edge - surface.uv) / divisor;
    float stepSize = min(min(toEdge.x, toEdge.y), Square(shiny)) * (1.0 / 16.0);
    return float4((ray * stepSize) * cb_settings.vRenderScale,
                  (direction.z * inverse) * stepSize, 1.0);
}

GiSearch StartGiSearch(IndirectSurface surface, GiHistory history, GiResponse response,
                       float spread, out GiSample center)
{
    GiSearch search;
    float depth = surface.depth;
    float distance = surface.distance;
    float shiny = response.gloss;
    float diffuse = response.diffuse;
    float specular = response.specular;
    float specularJitter = response.blur;
    float radial = surface.jitter * (1.0 - specularJitter);
    float noise = surface.spatialNoise;
    float gradient = frac(frac(noise * 0.06711056) * 52.982918);
    float angular = lerp(gradient, noise, specularJitter);
    float normalUp = saturate(surface.worldNormal.z);
#if PS_CASCADE
    float daylight = normalUp * (cb_fTodFactor * 0.5 + 0.5);
#else
    float rangeFade = surface.fadeSquared * normalUp;
#endif
    search.direction = lerp(surface.normal, surface.reflected, specular * (1.0 - normalUp * 0.066));
    float grazing = 1.0 - saturate(((1.0 - search.direction.z) - specular) + 1.0);
    float edgeFade = 1.0 - FourthPower(grazing);
    search.mip = SelectGiMip(surface, shiny);
    search.gridSize = GiGridSize(search.mip);
    float facing = saturate(1.0 + surface.facing);
    float facing4 = FourthPower(facing);
#if PS_CASCADE
    float rangeFade = surface.fadeSquared * daylight;
    float distant = saturate(rangeFade * 400.0);
#else
    float distant = min(1.0, rangeFade * 200.0);
#endif
    float falloff = distant * (1.0 - response.gloss4);
    float threshold = clamp(depth * depth * cb_settings.fThresholdBase, 0.001, 0.05);
    center = GiCenter(surface.uv);
    search.origin = center.position;
    search.edgeFade = edgeFade;
    search.facing4 = facing4;
    search.falloff = falloff;
    search.cutoff = (0.875 - falloff * 0.08) * response.coneWeight + falloff * 0.08;
    search.invSpread = rcp(1.0 - search.cutoff);
    search.rayStep = ProjectGiStep(surface, search.direction, shiny);
#if PS_CASCADE
    const float maxRadius = 160.0;
    const float reflectionRange = 1000.0;
#else
    const float maxRadius = 100.0;
    const float reflectionRange = 32.0;
#endif
    float radius = lerp(0.25, maxRadius, 1.0 - FourthPower(1.0 - depth * GI_DEPTH_SCALE));

    float projectedRadius = radius * cb_settings.fProjectionScale;
#if !ORTHO
    projectedRadius /= max(0.01, depth);
#endif
    float spacing = max(3.0, (projectedRadius * spread) * 0.5);
#if PS_ULTRA
    spacing *= 0.5;
#endif
    search.spacing = spacing;
    float jitter = saturate(spacing - 4.0);
#if PS_ULTRA
    float noiseScale = FourthPower(diffuse) * 0.9 + 0.05;
#else
    float noiseScale = FourthPower(diffuse) * 0.9 + 0.1;
#endif
    float phase = noise * noiseScale;
    search.radialJitter = radial * jitter;
    search.angularJitter = (angular * jitter) * noiseScale;

    float nearLimit = saturate((distance - 2.0) * 0.25);
    search.farLimit = saturate((distance - 4.0) * (1.0 / 6.0));
    float cacheBias = nearLimit * -10.0 + 12.0;
    float skip = clamp(history.hitCache * 12.0 - cacheBias, 0.0, 12.0);
    float start = phase * 0.98 + (response.gloss4 * skip) * (1.0 - abs(history.volatility));
    search.cursor = float4(surface.uv, rcp(-center.position.z), 1.0) + search.rayStep * start;
    float range = lerp(radius, reflectionRange, specular);
    search.maxDistance = max(radius, range);
    search.blur = max(Square(shiny), float(search.mip) * 0.25);
    search.threshold = threshold * 0.25;
    search.minDistance = threshold * (Square(shiny) * -0.9 + 1.0);
    search.invRange = rcp(range);
    search.thickness = depth * FourthPower(diffuse);
    search.rayStep *= 1.0 - saturate(start * (1.0 / 16.0));
    return search;
}

struct GiTrace
{
    float3 color;
    float weight;
    float distanceSum;
    float brightness;
    float count;
    float occlusion;
    float closest;
    float3 hitSum;
    float hits;
    float2 lastUv;
    float4 reach;   // XY and ZW are the independent extents of the two opposite rays.
    bool wasHit;
};

// When the ray crosses the depth surface, reverse it and bisect the step.
// Only the second tap of each pair contributes to the mean hit position.
GiSample AdvanceGiRay(inout GiSearch search, inout GiTrace trace, float2 offset, bool second)
{
    search.cursor += search.rayStep;
    trace.lastUv = search.cursor.xy + offset;
    GiSample tap;
    tap.position = SampleGi(trace.lastUv, search.mip, search.gridSize, search.origin,
                            tap.color, tap.offset);
    float delta = search.cursor.z * (tap.position.z - search.thickness * 3.5) + 1.0;
    bool hit = delta > search.threshold;
    trace.closest = min(trace.closest, hit ? search.cursor.w : trace.closest);
    search.rayStep *= hit == trace.wasHit ? 1.0 : -0.5;
    trace.wasHit = hit;
    if (second)
    {
        trace.hitSum += tap.position * float(hit);
        trace.hits += float(hit);
    }
    return tap;
}

float PeakRadiance(float3 color)
{
    return max(max(color.x, color.y), color.z);
}

void AccumulateGiPair(GiSearch search, inout GiTrace trace, GiSample a, GiSample b)
{
    float2 squared = float2(dot(a.offset, a.offset), dot(b.offset, b.offset));
    float2 inverse = rsqrt(max(0.000001, squared));
    float2 distance = squared * inverse;
    float2 behind = float2(float2(a.offset.z, b.offset.z) < 0.0);
    float3 front = a.offset * inverse.x;
    float3 back = b.offset * inverse.y;
    float2 facing = float2(dot(front, search.direction), dot(back, search.direction));
    float2 cone = min(1.0, saturate(facing - search.cutoff) * search.invSpread);
    float2 valid = float2(distance < search.maxDistance && distance > search.minDistance);
    trace.count += dot(valid, 1.0);
    float2 coverage = valid * cone;
    trace.occlusion += dot(coverage, 1.0);

    // Keep shortening the two sides independently as they encounter geometry.
    float2 opaque = coverage * behind;
    opaque *= opaque;
    float2 clear = 1.0 - opaque * opaque;
    trace.reach *= lerp(clear.xxyy, 1.0, search.blur);

    float2 fraction = saturate(distance * search.invRange);
    float2 weight = (1.0 - fraction * fraction) * cone;
    trace.color += a.color * weight.x + b.color * weight.y;
    trace.distanceSum += dot(distance, weight);
    trace.weight += dot(weight, 1.0);
    trace.brightness += PeakRadiance(a.color) * valid.x + PeakRadiance(b.color) * valid.y;
}

GiTrace TraceScreenGi(GiSearch search, float shiny)
{
    GiTrace trace = (GiTrace)0;
    trace.reach = 1.0;
    trace.closest = 12.0;
    trace.hits = 0.001;  // Also the denominator of the mean hit position.
    [unroll]
    for (int slice = 0; slice < 4; ++slice)
    {
        float start = ((1.0 + frac(search.radialJitter + slice * 0.25)) * search.spacing) * 0.98;
        float angle = (slice + search.angularJitter * 0.98) * (3.14159265 / 3.0);
        float2 direction = float2(sin(angle), cos(angle));
        float4 axis = direction.xyxy * cb_settings.vFlippedPixelSize.xyxy;
        axis *= 1.0 - shiny;
        [unroll]
        for (int ring = 0; ring < 2; ++ring)
        {
            // Preserve the signed direction and the first ring's multiply.
            // Packing radii into a vector can introduce an extra mad with +0.
            float4 offset = axis * (start + search.spacing * ring);
            float4 taps = offset * trace.reach;
            GiSample a = AdvanceGiRay(search, trace, taps.xy, false);
            GiSample b = AdvanceGiRay(search, trace, -taps.zw, true);
            AccumulateGiPair(search, trace, a, b);
        }
    }
    return trace;
}
#endif
