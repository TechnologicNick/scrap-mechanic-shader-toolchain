#if SM_SCREEN_GI
struct GiSearch
{
    float3 direction;
    float cutoff;
    float invSpread;
    float3 origin;
    uint mip;
    float2 gridSize;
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
    float fade;
    float4 rayStep;
    float4 cursor;
};

uint SelectGiMip(IndirectSurface surface, float shiny)
{
    float rough = 1.0 - Square(shiny);
    float jump = RelativeDepthJump(surface.uv, surface.depth);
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
    float scale = (cb_f720To4K + cb_f720To4K) * rough;
#else
    float scale = dot(cb_f720To4K.xx, rough.xx);
#endif
    return min(maxMip, (uint)ceil((jump * -4.0 + 4.0) * scale));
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
    float stepSize = min(Square(shiny), min(toEdge.x, toEdge.y)) * (1.0 / 16.0);
    return float4((ray * stepSize) * cb_settings.vRenderScale,
                  (inverse * direction.z) * stepSize, 1.0);
}

GiSearch StartGiSearch(IndirectSurface surface, GiHistory history, GiSample center, float shiny)
{
    GiSearch search;
    float depth = surface.depth;
    float distance = length(surface.position);
    float diffuse = 1.0 - shiny;
    float specular = 1.0 - FourthPower(diffuse);
    float normalUp = saturate(mul((float3x3)viewToWorld, surface.normal).z);
    float3 reflected = surface.reflected;
    search.direction = lerp(surface.normal, reflected, specular * (1.0 - normalUp * 0.066));
    float facing = saturate(surface.facing + 1.0);
    float grazing = 1.0 - saturate(((1.0 - search.direction.z) - specular) + 1.0);
#if PS_CASCADE
    float daylight = (cb_fTodFactor * 0.5 + 0.5) * normalUp;
    float distant = saturate((Square(saturate(depth * 0.002)) * daylight) * 400.0);
#else
    float distant = min(1.0, (Square(saturate(depth * 0.002)) * normalUp) * 200.0);
#endif
    float falloff = distant * (1.0 - FourthPower(shiny));
    search.fade = (1.0 - FourthPower(grazing)) * (FourthPower(facing) * (1.0 - falloff));
    search.fade *= cb_settings.fInvSSGIKillSwitch;
    search.cutoff = lerp(falloff * 0.08, 0.875, 1.0 - Square(diffuse));
    search.invSpread = rcp(1.0 - search.cutoff);
    search.origin = center.position;
    search.mip = SelectGiMip(surface, shiny);
    search.gridSize = GiGridSize(search.mip);

    float threshold = clamp(depth * depth * cb_settings.fThresholdBase, 0.001, 0.05);
    search.threshold = threshold * 0.25;
    search.thickness = depth * FourthPower(diffuse);
    search.minDistance = threshold * (Square(shiny) * -0.9 + 1.0);
    search.blur = max(Square(shiny), float(search.mip) * 0.25);
#if PS_CASCADE
    const float maxRadius = 160.0;
    const float reflectionRange = 1000.0;
#else
    const float maxRadius = 100.0;
    const float reflectionRange = 32.0;
#endif
    float radius = lerp(0.25, maxRadius, 1.0 - FourthPower(1.0 - depth * GI_DEPTH_SCALE));
    float range = lerp(radius, reflectionRange, specular);
    search.maxDistance = max(radius, range);
    search.invRange = rcp(range);

    float projectedRadius = radius * cb_settings.fProjectionScale;
#if !ORTHO
    projectedRadius /= max(0.01, depth);
#endif
    float spacing = max(3.0, (history.spread * projectedRadius) * 0.5);
#if PS_ULTRA
    spacing *= 0.5;
    float noiseScale = FourthPower(diffuse) * 0.9 + 0.05;
#else
    float noiseScale = FourthPower(diffuse) * 0.9 + 0.1;
#endif
    search.spacing = spacing;
    float jitter = saturate(spacing - 4.0);
    float specularJitter = min(1.0, shiny * 4.0);
    float timeNoise = abs(surface.noise) + abs(surface.noise);
    float noise = surface.spatialNoise;
    float gradient = frac(frac(noise * 0.06711056) * 52.982918);
    search.radialJitter = jitter * (timeNoise * (1.0 - specularJitter));
    search.angularJitter = noiseScale * (jitter * lerp(gradient, noise, specularJitter));

    float nearLimit = saturate((distance - 2.0) * 0.25);
    search.farLimit = saturate((distance - 4.0) * (1.0 / 6.0));
    float cacheBias = nearLimit * -10.0 + 12.0;
    float skip = clamp(history.hitCache * 12.0 - cacheBias, 0.0, 12.0);
    float start = (noise * noiseScale) * 0.98 + (FourthPower(shiny) * skip) * (1.0 - abs(history.volatility));
    search.rayStep = ProjectGiStep(surface, search.direction, shiny);
    search.cursor = float4(surface.uv, rcp(-center.position.z), 1.0) + search.rayStep * start;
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
    float2 reach;
    bool wasHit;
};

// When the ray crosses the depth surface, reverse it and bisect the step.
// Only the second tap of each pair contributes to the mean hit position.
GiSample AdvanceGiRay(inout GiSearch search, inout GiTrace trace, float2 offset, bool second)
{
    search.cursor += search.rayStep;
    trace.lastUv = search.cursor.xy + offset;
    GiSample tap = SampleGi(trace.lastUv, search.mip, search.gridSize, search.origin);
    float delta = search.cursor.z * (tap.position.z - search.thickness * 3.5) + 1.0;
    bool hit = delta > search.threshold;
    trace.closest = min(trace.closest, hit ? search.cursor.w : trace.closest);
    search.rayStep *= hit == trace.wasHit ? 1.0 : -0.5;
    trace.wasHit = hit;
    if (second)
    {
        trace.hits += float(hit);
        trace.hitSum += tap.position * float(hit);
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
    float2 distance = inverse * squared;
    float2 facing = float2(dot(a.offset * inverse.x, search.direction),
                           dot(b.offset * inverse.y, search.direction));
    float2 cone = min(1.0, saturate(facing - search.cutoff) * search.invSpread);
    float2 valid = float2(distance < search.maxDistance && distance > search.minDistance);
    trace.count += dot(valid, 1.0);
    trace.occlusion += dot(cone * valid, 1.0);

    // Keep shortening the two sides independently as they encounter geometry.
    float2 opaque = float2(float2(a.offset.z, b.offset.z) < 0.0) * (cone * valid);
    opaque *= opaque;
    float2 clear = 1.0 - opaque * opaque;
    trace.reach *= lerp(clear, 1.0, search.blur);

    float2 fraction = saturate(distance * search.invRange);
    float2 weight = cone * (1.0 - fraction * fraction);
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
    trace.hits = 0.001;
    [unroll]
    for (int slice = 0; slice < 4; ++slice)
    {
        float angle = (slice + search.angularJitter * 0.98) * (3.14159265 / 3.0);
        float2 axis = float2(sin(angle), cos(angle)) * cb_settings.vFlippedPixelSize;
        axis *= 1.0 - shiny;
        float start = (search.spacing * (1.0 + frac(search.radialJitter + slice * 0.25))) * 0.98;
        [unroll]
        for (int ring = 0; ring < 2; ++ring)
        {
            float2 offset = axis * (start + search.spacing * ring);
            GiSample a = AdvanceGiRay(search, trace, offset * trace.reach.x, false);
            GiSample b = AdvanceGiRay(search, trace, -offset * trace.reach.y, true);
            AccumulateGiPair(search, trace, a, b);
        }
    }
    return trace;
}
#endif
