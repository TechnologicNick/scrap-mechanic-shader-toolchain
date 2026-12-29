#if SM_SCREEN_GI
// Reciprocal of the encoded depth interval (800 - 0.1) in the shader.
static const float GI_DEPTH_SCALE = 0.0012501562;

float Square(float x)
{
    return x * x;
}

float FourthPower(float x)
{
    return Square(Square(x));
}

struct GiHistory
{
    float volatility;
    float hitCache;
    float stability;
    float nearFade;
    float spread;
};

GiHistory ReprojectGi(IndirectSurface surface, float shiny)
{
    float3 world = mul(viewToWorld, float4(surface.position, 1.0)).xyz;
    float4 previous = mul(cb_xPrevWorldToViewProjection, float4(world, 1.0));
    float2 uv = previous.xy / previous.w * float2(0.5, -0.5) + 0.5;
    float2 sampleUv = min(uv * cb_settings.vRenderScale, cb_settings.vRenderScale);

    GiHistory history;
    history.volatility = tVolatile.SampleLevel(PointClampClamp_s, sampleUv, 0.0);
    history.nearFade = saturate((surface.depth - 0.8) * 4.0) * 0.2 + 0.8;
    float stability = 1.0 - FourthPower(abs(history.volatility));
    if (history.volatility < 0.0)
    {
        uv = surface.screenUv;
        stability = Square((1.0 - stability) * (1.0 - history.nearFade * 0.6));
    }
    history.stability = stability * cb_fRenderScaleStability;
    float2 cacheUv = min(uv * cb_vPrevRenderScale, cb_vPrevRenderScale);
    history.hitCache = tHitCache.SampleLevel(PointClampClamp_s, cacheUv, 0.0);
    float missing = (1.0 - shiny) * (1.0 - history.hitCache);
#if PS_CASCADE
    float spread = missing * 3.5 + 0.5;
#else
    float spread = missing * (2.5 - saturate(surface.depth * 0.001)) + 0.5;
#endif
    history.spread = lerp(spread, 1.0, max(FourthPower(shiny), Square(history.volatility) * 0.125));
    return history;
}

struct GiSample
{
    float3 color;
    float3 position;
    float3 offset;
};

float2 GiGridSize(uint mip)
{
#if PS_ULTRA
    return float2(cb_settings.vuSize >> mip);
#else
    return float2(cb_settings.vuSize >> (mip + 1));
#endif
}

GiSample GiCenter(float2 uv)
{
    GiSample center;
    float2 size = GiGridSize(0);
    float scale = cb_hdr.fMaxDepth - 0.1;
#if PS_ULTRA
    center.color = GatherCascadeCenterIndirect(tSSGITemporal, PointClampClamp_s, uv);
    float depth = dot(GatherCascadeDepth(tSSGITemporal, PointClampClamp_s, uv, scale), 0.25);
#else
    float2 encoded = tSSGITemporal.Load(int3(uint2(uv * size), 0));
    center.color = DecodeCascadeIndirect(uint(encoded.x * CASCADE_PACK_SCALE + 0.5));
    float depth = encoded.y * encoded.y * scale + 0.1;
#endif
    center.position = DepthGridPosition(uv, size, depth);
    center.offset = 0.0;
    return center;
}

GiSample SampleGi(float2 uv, uint mip, float3 origin)
{
    GiSample tap;
    if (all(uv <= 1.0) && all(uv >= 0.0))
    {
        float2 size = GiGridSize(mip);
        float2 encoded = tSSGITemporal.Load(int3(uint2(uv * size), mip));
        tap.color = DecodeCascadeIndirect(uint(encoded.x * CASCADE_PACK_SCALE + 0.5));
        float scale = cb_hdr.fMaxDepth - 0.1;
#if PS_ULTRA
        // The mip is also a diagonal texel offset for the depth gather.
        float4 depths = tSSGITemporal.GatherGreen(PointClampClamp_s, uv, int2(mip, mip));
        float depth = dot(depths * depths * scale + 0.1, 0.25);
#else
        float depth = encoded.y * encoded.y * scale + 0.1;
#endif
        tap.position = DepthGridPosition(uv, size, depth);
        tap.offset = tap.position - origin;
    }
    else
    {
        tap.color = 0.0;
        tap.position = float3(0.0, 0.0, 800.0);
        tap.offset = tap.position;
    }
    return tap;
}
#endif
