#if SM_DEFERRED_LIGHT && !PS_SHADOW_QUALITY_OFF
#if PS_DIRECTIONAL_LIGHT
#define SM_CLOUD_SHADOW 1
#if !PS_TEMPORAL_AO_CASCADE
#define SM_CASCADES 1
#endif
#endif
#if !PS_SHADER_QUALITY_LOW
#define SM_SPOT_FILTER 1
#endif
#elif (PS_SHADER_QUALITY_HIGH && (SM_GLASS_PASS || (PS_PERM_GFORWARD && PS_GLASS_OPAQUE))) || SM_WATER_SHADOWS
#define SM_CLOUD_SHADOW 1
#if SM_GLASS_PASS || SM_WATER_SHADOWS
#define SM_CASCADES 1
#endif
#endif

#if SM_CLOUD_SHADOW
// Trace the sun ray to the cloud shell, then soften the coverage threshold.
float CloudShadow(float3 world)
{
    float shadow = 0.0;
    if (cb_clouds.fCloudShadowCoveragesInv < 1.0)
    {
        float3 offset = world - cb_clouds.vPlanetCenter;
        float along = dot(offset, -cb_vDirectionalLightDirectionWorld);
        float radiusError = dot(offset, offset) - cb_clouds.fAtmosphereRadiusSqr;
        float root = sqrt(max(0.0, along * along - radiusError));
        float distance = max(-along + root, -along - root);
        float2 scroll = -cb_vDirectionalLightDirectionWorld.xy * distance + cb_clouds.vRawScroll.xy;
        float2 uv = (world.xy + scroll) * 9.2307695e-05;
        float density = tCloudMap.SampleLevel(LinearWrapWrap_s, uv, 0).x;
        float edge = 1.0 - min(1.0, (density - cb_clouds.fCloudShadowCoveragesInv) * 5.88235283);
        float fade = 1.0 - saturate((0.3 - edge) * (1.0 / edge));
        float limit = 1.0 - cb_clouds.fCloudCoveragesInv * cb_clouds.fCloudCoveragesInv;
        fade *= fade;
        shadow = edge < 0.3 ? min(limit, 1.0 - fade * fade) : 0.0;
    }
    return shadow;
}
#endif

#if SM_SPOT_FILTER
// Filter nearby spots in the 2D light atlas. Farther lights take one comparison.
float FilterSpot(float2 atlasUv, float reference, float depth)
{
#if PS_SHADER_QUALITY_HIGH
    const float limit = 24.0;
#else
    const float limit = 12.0;
#endif
    float visibility;
    if (depth > limit)
    {
        visibility = tShadowAtlas.SampleCmpLevelZero(sShadowSamplerLinear_s, atlasUv, reference);
    }
    else
    {
        float2 texel = atlasUv * cb_cluster.vShadowAtlasDims + 0.5;
        float2 base = floor(texel);
        float2 uv = base * cb_cluster.vShadowAtlasPixelSize;
        float4 nw = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2(-2, -2));
        float4 n  = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 0, -2));
        float4 ne = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 2, -2));
        float4 w  = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2(-2,  0));
        float4 c  = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference);
        float4 e  = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 2,  0));
        float4 sw = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2(-2,  2));
        float4 s  = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 0,  2));
        float4 se = tShadowAtlas.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 2,  2));
        visibility = FilterShadowQuads(texel - base, nw, n, ne, w, c, e, sw, s, se);
    }
    return visibility;
}
#endif

#if SM_CASCADES
// Test cascades from near to far. Layer four is the sentinel for a miss.
struct CascadeProjection
{
    float3 coordinate;
    float2 edge;
    uint layer;
    bool inside;
};

CascadeProjection ProjectCascade(float3 world, uint layer, uint fallback)
{
    CascadeProjection p;
    p.coordinate = mul(cb_arrCascades[layer], float4(world, 1)).xyz;
    float3 centered = abs(p.coordinate - 0.5);
    p.edge = centered.xy;
    p.inside = all(centered <= (layer == 3 ? 1.0 : 0.5));
    p.layer = p.inside ? layer : fallback;
    return p;
}

uint SelectCascade(float3 world, out float3 coordinate, out float2 edge)
{
    CascadeProjection p = ProjectCascade(world, 0, 4);
    if (!p.inside)
    {
        p = ProjectCascade(world, 1, p.layer);
        if (!p.inside)
        {
            p = ProjectCascade(world, 2, p.layer);
            if (!p.inside)
                p = ProjectCascade(world, 3, p.layer);
        }
    }
    coordinate = p.coordinate;
    edge = p.edge;
    return p.layer;
}

#endif

#if SM_CASCADES || VS_SHADOWS
float FilterCascade(float3 coordinate, uint layer, float cameraFade)
{
    float bias = (2.0 * float(layer) + 1.0) * cameraFade;
    float reference = coordinate.z + bias * 0.00006;
    float2 texel = coordinate.xy * cb_vCascadeSize + 0.5;
    float2 base = floor(texel);
    float3 uv = float3(base * cb_vCascadePixelSize, layer);
#if PS_SHADER_QUALITY_LOW
    return FilterShadowSeven(taCascades, sShadowSamplerLinear_s, uv, reference, texel - base)
        * (1.0 / 7.0);
#else
    float4 nw = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2(-2, -2));
    float4 n  = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 0, -2));
    float4 ne = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 2, -2));
    float4 w  = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2(-2,  0));
    float4 c  = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference);
    float4 e  = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 2,  0));
    float4 sw = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2(-2,  2));
    float4 s  = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 0,  2));
    float4 se = taCascades.GatherCmp(sShadowSamplerLinear_s, uv, reference, int2( 2,  2));
    return FilterShadowQuads(texel - base, nw, n, ne, w, c, e, sw, s, se);
#endif
}

#endif

#if SM_CASCADES
float CascadeVisibility(float3 world, float viewZ)
{
    float3 coordinate;
    float2 edge;
    uint layer = SelectCascade(world, coordinate, edge);
    if (layer > 3) return 1.0;

    float cameraFade = 1.0 + viewZ * cb_vInverseCameraRange.x;
    float border = max(edge.x, edge.y);
    float boundary = 1.0 - max(1.0 - coordinate.z * cb_vCascadeSplits[layer], border + border);
    float width = 0.11 * (float(layer) + 1.0);
    float visibility = FilterCascade(coordinate, layer, cameraFade);
    if (boundary < width)
    {
        float blend = saturate(boundary / width);
        if (layer == 3)
            visibility = lerp(1.0, visibility, blend);
        else
        {
            float3 next = mul(cb_arrCascades[layer + 1], float4(world, 1)).xyz;
            float adjacent = FilterCascade(next, layer + 1, cameraFade);
            visibility = lerp(adjacent, visibility, blend);
        }
    }
    return visibility;
}

#if !SM_DEFERRED_LIGHT && !SM_UPSCALE
float TransparentVisibility(float3 world, float viewZ, float nDotL)
{
    float visibility = 1.0;
    if (cb_fTransparentUseCascade != 0.0)
    {
        float fade = min(1.0, (abs(nDotL) + 0.4) * (1.0 / 0.6));
        visibility = fade * fade * (3.0 + -2.0 * fade) * CascadeVisibility(world, viewZ);
    }
    return saturate(visibility - CloudShadow(world));
}
#endif
#endif
