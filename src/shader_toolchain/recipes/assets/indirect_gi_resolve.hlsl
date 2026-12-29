#if SM_SCREEN_GI
float ResolveHitCache(IndirectSurface surface, GiHistory history, GiSearch search, GiTrace trace,
                      float shiny, out float estimated)
{
    float weighted = max(0.001, search.maxDistance) * trace.weight;
    float distance = trace.weight != 0.0 ? saturate(trace.distanceSum * rcp(weighted)) : 0.5;
    float near = 1.0 - distance * Square(trace.count * (1.0 / 16.0));
    estimated = lerp(near, trace.closest * (1.0 / 12.0), FourthPower(shiny));

    float3 cameraDelta = viewToWorld._m03_m13_m23 - cb_xPrevViewToWorld._m03_m13_m23;
    float tolerance = max(0.01, pow(max(0.01, surface.depth), 1.5) * 0.005);
    float still = 1.0 - min(1.0, length(cameraDelta) / tolerance);
    float motion = history.volatility >= 0.0 ? still * 0.2 + 0.8 : 1.0;
    float rate = saturate(surface.depth * 0.1) * 0.139999986 + 0.069999993;
    float persistence = motion * (cb_fFrameRateScale * rate + 0.75);
    persistence *= lerp(0.8, 1.0, history.stability);
    persistence *= history.nearFade;
    float blend = saturate(lerp(persistence, 0.82, FourthPower(shiny)));
    return lerp(estimated, history.hitCache, blend);
}

float3 NormalizeBounce(IndirectSurface surface, GiSample center, GiTrace trace, float shiny)
{
    float diffuse = 1.0 - shiny;
    float specular = 1.0 - FourthPower(diffuse);
    float3 sum = trace.color / ((1.0 - Square(diffuse)) * 2.0 + 1.0);
#if PS_CASCADE
    float gain = saturate(surface.depth * 0.001) * 7.0 + 1.0;
#else
    float gain = saturate(surface.depth * 0.001) * 8.0 + 4.0;
#endif
    float dim = max(0.0, 1.0 - trace.brightness * 0.5);
    float scale = max(0.45, gain - dim * gain);
    scale = lerp(scale, 0.0, shiny);
    scale = max(scale, max(trace.brightness, 0.5) * (1.0 / 16.0));
    scale = min(specular * 24.0 + 8.0, scale);
    float3 bounced = trace.count != 0.0 ? sum / (scale * trace.count) : 0.0;
    float threshold = 16.0 / (specular * -7.5 + 8.0);
    float confidence = 1.0 - Square(1.0 - saturate((trace.count - 2.0) / threshold));
#if PS_ULTRA
    float3 local = center.color * (1.0 / 64.0);
#else
    float3 local = center.color * (1.0 / 16.0);
#endif
    local *= (1.0 - FourthPower(shiny)) * 0.5 + 0.5;
    local *= cb_fTodFactor + 1.0;
    return bounced * confidence + local;
}

float EdgeDistance(float2 uv)
{
    float2 delta = uv - 0.5;
    return max(abs(delta.x), abs(delta.y));
}

struct ScreenBounce
{
    float3 color;
    float hitCache;
    float probeWeight;
    float ao;
};

ScreenBounce ResolveScreenGi(IndirectSurface surface, float materialTag, float shiny, float ao,
                            GiHistory history)
{
    ScreenBounce result = (ScreenBounce)0;
    result.hitCache = 1.0;
    result.ao = ao;
    if (surface.depth < cb_hdr.fMaxDepth)
    {
        GiSample center = GiCenter(surface.uv);
        GiSearch search = StartGiSearch(surface, history, center, shiny);
        GiTrace trace = TraceScreenGi(search, shiny);
        float estimated;
        result.hitCache = ResolveHitCache(surface, history, search, trace, shiny, estimated);
        float3 bounce = NormalizeBounce(surface, center, trace, shiny);

        float3 hit = trace.hitSum / trace.hits;
        float distance = length(hit - center.position);
        float extent = max(1.0, length(surface.position) * 0.5);
        float proximity = 1.0 - min(1.0, distance / extent);
        float density = (trace.weight - 5.0) * 0.125;
        float edge = 1.0 - EdgeDistance(trace.lastUv) * 2.0;
        float vignette = min(1.0, Square(1.0 - FourthPower(EdgeDistance(surface.screenUv) * 2.0)));
        float valid = 1.0 - Square(1.0 - saturate(hit.z * -800.0));
        float distanceLimit = saturate(surface.depth * 0.01) * -25.0 + 35.0;
        float nearby = 1.0 - min(1.0, distance / distanceLimit);
        float visibility = materialTag == 240.0 / 255.0 ? 1.0 : nearby;
        visibility *= visibility;
        if (visibility * (density * FourthPower(Square(shiny))) > 0.1)
        {
#if PS_ULTRA
            float3 reflected = tSSR.SampleLevel(LinearClampClamp_s, trace.lastUv, search.mip);
#else
            uint2 pixel = uint2(trace.lastUv * GiGridSize(search.mip));
            float3 reflected = tSSR.Load(int3(pixel, search.mip));
#endif
            bounce = lerp(bounce, reflected, density * (Square(shiny) * Square(edge)));
        }

        float border = 1.0 - Square(edge);
        float mismatch = min(1.0, abs(estimated - history.hitCache));
        float agreement = saturate((border - mismatch) + 1.0);
        float stable = saturate((1.0 - abs(history.volatility)) + border);
        float strength = vignette * (agreement * (stable * (visibility * valid)));
        float base = materialTag >= 240.0 / 255.0 ? 0.0 : 1.0;
        strength = max(strength, (base - search.farLimit) + 1.0);
        result.color = search.fade * (strength * bounce);
        result.probeWeight = 1.0 - saturate(search.fade * (density * FourthPower(proximity)));

#if SM_INDIRECT_AO
        float clear = 1.0 - trace.occlusion * (1.5 / 16.0);
        clear = lerp(clear, 1.0, min(1.0, shiny * 4.0));
        float range = saturate(surface.depth * GI_DEPTH_SCALE);
        float scale = lerp(0.5, 0.6, range * FourthPower(range));
        float farFade = saturate((length(surface.position) - 299.9) * 0.002);
        float weight = scale * (1.0 - farFade);
        clear = (1.0 - weight) + clear * weight;
        clear = lerp(1.0, clear, min(1.0, max(ao, clear)));
        result.ao = saturate(ao - (1.0 - clear));
        float gain = Square(edge) * (FourthPower(1.0 - shiny) * Square(result.ao));
        result.color *= gain * 0.8 + 1.0;
#endif
    }
    return result;
}
#endif
