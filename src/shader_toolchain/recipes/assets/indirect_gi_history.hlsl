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

// The same powers govern ray spread, distance, hit confidence and the
// transition from diffuse bounce to a sharp reflection.
struct GiResponse
{
    float depthFade;
    float gloss;
    float gloss4;
    float gloss8;
    float diffuse;
    float coneWeight;
    float specular;
    float blur;
};

GiResponse GiMaterialResponse(float gloss, float depth)
{
    GiResponse response;
    response.gloss = gloss;
    response.gloss4 = FourthPower(gloss);
    response.gloss8 = Square(response.gloss4);
    response.diffuse = 1.0 - gloss;
    float diffuse2 = Square(response.diffuse);
    float diffuse4 = Square(diffuse2);
    response.coneWeight = 1.0 - diffuse2;
    response.specular = 1.0 - diffuse4;
    response.blur = min(1.0, gloss * 4.0);
    response.depthFade = saturate(depth * 0.001);
    return response;
}

struct GiHistory
{
    float volatility;
    float hitCache;
    float stability;
    float nearFade;
};

GiHistory ReprojectGi(IndirectSurface surface)
{
    float3 world = surface.world;
    float4 previous = mul(cb_xPrevWorldToViewProjection, float4(world, 1.0));
    float2 uv = previous.xy / previous.w * float2(0.5, -0.5) + 0.5;
    float2 sampleUv = min(uv * cb_settings.vRenderScale, cb_settings.vRenderScale);

    GiHistory history;
    history.volatility = tVolatile.SampleLevel(PointClampClamp, sampleUv, 0.0);
    history.nearFade = NearHistoryWeight(surface.depth);
    float stability = 1.0 - FourthPower(abs(history.volatility));
    if (history.volatility < 0.0)
    {
        uv = surface.screenUv;
        stability = Square((1.0 - stability) * (1.0 - history.nearFade * 0.6));
    }
    history.stability = stability * cb_fRenderScaleStability;
    float2 cacheUv = min(uv * cb_vPrevRenderScale, cb_vPrevRenderScale);
    history.hitCache = tHitCache.SampleLevel(PointClampClamp, cacheUv, 0.0);
    return history;
}

float GiSpread(GiHistory history, GiResponse response)
{
    float missing = (1.0 - history.hitCache) * response.diffuse;
#if PS_CASCADE
    float spread = missing * 3.5 + 0.5;
#else
    float spread = missing * (2.5 - response.depthFade) + 0.5;
#endif
    return lerp(spread, 1.0, max(response.gloss4, Square(history.volatility) * 0.125));
}

struct ScreenGi
{
    GiHistory history;
    GiResponse response;
    float spread;
    bool traceEnabled;
    bool water;
    bool deferred;
};

struct GiSample
{
    float3 color;
    float3 offset;
    float3 position;
};

uint2 GiGridSize(uint mip)
{
#if PS_ULTRA
    return uint2(cb_settings.vuSize >> mip);
#else
    return uint2(cb_settings.vuSize >> (mip + 1));
#endif
}

GiSample GiCenter(float2 uv)
{
    GiSample center;
    float2 size = GiGridSize(0);
#if PS_ULTRA
    float4 encoded = tSSGITemporal.Gather(PointClampClamp, uv);
    float4 encodedDepth = tSSGITemporal.GatherGreen(PointClampClamp, uv);
    center.color = DecodeCascadeCenterIndirect(encoded);
    float depth = dot(DecodeCascadeDepthQuad(encodedDepth, cb_hdr.fMaxDepth), 0.25);
#else
    float2 encoded = tSSGITemporal.Load(int3(uint2(uv * size), 0));
    center.color = UnpackRadiance(encoded.x);
    float squared = encoded.y * encoded.y;
    float scale = cb_hdr.fMaxDepth - 0.1;
    float depth = squared * scale + 0.1;
#endif
    float2 planeUv = SnapToDepthGrid(uv * cb_settings.vInvRenderScale, size);
    center.position = DepthGridPosition(planeUv, depth);
    center.offset = 0.0;
    return center;
}

// An off-screen tap has a fixed far offset, independent of the ray origin.
float3 SampleGi(float2 uv, uint mip, uint2 dimensions, float3 origin,
                out float3 color, out float3 offset)
{
    float3 position;
    if (all(uv <= 1.0) && all(uv >= 0.0))
    {
        float2 size = float2(dimensions);
        float2 encoded = tSSGITemporal.Load(int3(uint2(uv * size), mip));
        color = UnpackRadiance(encoded.x);
        float scale = cb_hdr.fMaxDepth - 0.1;
#if PS_ULTRA
        // The mip is also a diagonal texel offset for the depth gather.
        float4 depths = tSSGITemporal.GatherGreen(PointClampClamp, uv, int2(mip, mip));
        float depth = dot(depths * depths * scale + 0.1, 0.25);
#else
        float depth = encoded.y * encoded.y * scale + 0.1;
#endif
        float2 planeUv = SnapToDepthGrid(uv * cb_settings.vInvRenderScale, size);
        position = DepthGridPosition(planeUv, depth);
        offset = position - origin;
    }
    else
    {
        color = 0.0;
        position = float3(0.0, 0.0, 800.0);
        offset = position;
    }
    return position;
}
#endif
