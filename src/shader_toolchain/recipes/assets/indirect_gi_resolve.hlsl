#if SM_SCREEN_GI
float ResolveHitCache(IndirectSurface surface, GiHistory history, GiSearch search, GiTrace trace,
                      GiResponse response, out float estimated)
{
    float weighted = max(0.001, search.maxDistance) * trace.weight;
    float distance = trace.weight != 0.0 ? saturate(trace.distanceSum * rcp(weighted)) : 0.5;
    float near = 1.0 - distance * Square(trace.count * (1.0 / 16.0));
    estimated = lerp(near, trace.closest * (1.0 / 12.0), response.gloss4);

    float3 cameraDelta = viewToWorld._m03_m13_m23 - cb_xPrevViewToWorld._m03_m13_m23;
    float still = CameraStability(surface.depth, length(cameraDelta));
    float motion = history.volatility >= 0.0 ? still * 0.2 + 0.8 : 1.0;
    float rate = saturate(surface.depth * 0.1) * 0.139999986 + 0.069999993;
    float persistence = (cb_fFrameRateScale * rate + 0.75) * motion;
    persistence *= lerp(0.8, 1.0, history.stability);
    persistence *= history.nearFade;
    float blend = saturate(lerp(persistence, 0.82, response.gloss4));
    return lerp(estimated, history.hitCache, blend);
}

float3 NormalizeBounce(IndirectSurface surface, GiSample center, GiTrace trace, GiResponse response)
{
    float shiny = response.gloss;
    float specular = response.specular;
    float3 sum = trace.color / (response.coneWeight * 2.0 + 1.0);
#if PS_CASCADE
    float gain = saturate(surface.depth * 0.001) * 7.0 + 1.0;
#else
    float gain = saturate(surface.depth * 0.001) * 8.0 + 4.0;
#endif
    float dim = max(0.0, 1.0 - trace.brightness * 0.5);
    float scale = max(0.45, gain - dim * gain);
    scale = lerp(scale, 0.0, shiny);
    scale = max(max(trace.brightness, 0.5) * (1.0 / 16.0), scale);
    scale = min(specular * 24.0 + 8.0, scale);
    float3 bounced = trace.count != 0.0 ? sum / (scale * trace.count) : 0.0;
    float threshold = 16.0 / (specular * -7.5 + 8.0);
    float confidence = 1.0 - Square(1.0 - saturate((trace.count - 2.0) / threshold));
#if PS_ULTRA
    float3 local = center.color * (1.0 / 64.0);
#else
    float3 local = center.color * (1.0 / 16.0);
#endif
    local *= (1.0 - response.gloss4) * 0.5 + 0.5;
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
    float2 ao;   // Visibility for the bounced light and the output alpha.
};

ScreenBounce ResolveScreenGi(IndirectSurface surface, ScreenGi gi, float2 ao)
{
    GiHistory history = gi.history;
    GiResponse response = gi.response;
    float shiny = response.gloss;
    ScreenBounce result = (ScreenBounce)0;
    result.hitCache = 1.0;
    result.ao = ao;
    if (gi.traceEnabled)
    {
        GiSample center;
        GiSearch search = StartGiSearch(surface, history, response, gi.spread, center);
        GiTrace trace = TraceScreenGi(search, shiny);
        float estimated;
        result.hitCache = ResolveHitCache(surface, history, search, trace, response, estimated);
        float3 bounce = NormalizeBounce(surface, center, trace, response);

        float3 hit = trace.hitSum / trace.hits;
        float distance = length(hit - center.position);
        float extent = max(1.0, surface.distance * 0.5);
        float proximity = 1.0 - min(1.0, distance / extent);
        float density = (trace.weight - 5.0) * 0.125;
        float edge = 1.0 - EdgeDistance(trace.lastUv) * 2.0;
        float vignette = min(1.0, Square(1.0 - FourthPower(EdgeDistance(surface.screenUv) * 2.0)));
        float valid = 1.0 - Square(1.0 - saturate(hit.z * -800.0));
        float distanceLimit = saturate(surface.depth * 0.01) * -25.0 + 35.0;
        float nearby = 1.0 - min(1.0, distance / distanceLimit);
        float visibility = gi.water ? 1.0 : nearby;
        visibility *= visibility;
        if (visibility * (density * response.gloss8) > 0.1)
        {
#if PS_ULTRA
            float3 reflected = tSSR.SampleLevel(LinearClampClamp, trace.lastUv, search.mip);
#else
            uint2 pixel = uint2(trace.lastUv * float2(search.gridSize));
            float3 reflected = tSSR.Load(int3(pixel, search.mip));
#endif
            bounce = lerp(bounce, reflected, density * (Square(shiny) * Square(edge)));
        }

        float border = 1.0 - Square(edge);
        float mismatch = min(1.0, abs(estimated - history.hitCache));
        float agreement = saturate((border - mismatch) + 1.0);
        float stable = saturate((1.0 - abs(history.volatility)) + border);
        float strength = visibility * valid * stable * agreement * vignette;
        float base = gi.deferred ? 0.0 : 1.0;
        strength = max((base - search.farLimit) + 1.0, strength);
        float3 incident = bounce * strength;
        float fade = ((1.0 - search.falloff) * search.facing4) * search.edgeFade;
        fade *= cb_settings.fInvSSGIKillSwitch;
        result.color = incident * fade;
        result.probeWeight = 1.0 - saturate(fade * (density * FourthPower(proximity)));

#if SM_INDIRECT_AO
        float clear = 1.0 - trace.occlusion * (1.5 / 16.0);
        clear = lerp(clear, 1.0, response.blur);
        float range = saturate(surface.depth * GI_DEPTH_SCALE);
        float scale = lerp(0.5, 0.6, FourthPower(range) * range);
        float farFade = saturate((surface.distance - 299.9) * 0.002);
        float weight = scale * (1.0 - farFade);
        clear = (1.0 - weight) + clear * weight;
        clear = lerp(1.0, clear, min(1.0, max(ao.x, clear)));
        result.ao.x = saturate(ao.x - (1.0 - clear));
        float gain = Square(edge) * (FourthPower(1.0 - shiny) * Square(result.ao.x));
        result.color *= gain * 0.8 + 1.0;
        result.ao.y = result.ao.x;
#endif
    }
    return result;
}
#endif
