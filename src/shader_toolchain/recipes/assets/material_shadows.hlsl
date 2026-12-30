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
        float density = tCloudMap.SampleLevel(LinearWrapWrap, uv, 0).x;
        float edge = 1.0 - min(1.0, (density - cb_clouds.fCloudShadowCoveragesInv) * 5.88235283);
        bool inside = edge < 0.3;
        float limit = 1.0 - cb_clouds.fCloudCoveragesInv * cb_clouds.fCloudCoveragesInv;
        float fade = 1.0 - saturate((0.3 - edge) * (1.0 / edge));
        fade *= fade;
        shadow = inside ? min(limit, 1.0 - fade * fade) : 0.0;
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
        visibility = tShadowAtlas.SampleCmpLevelZero(sShadowSamplerLinear, atlasUv, reference);
    }
    else
    {
        float2 texel = cb_cluster.vShadowAtlasDims * atlasUv + 0.5;
        float2 base = floor(texel);
        float2 f = texel - base;
        float2 uv = base * cb_cluster.vShadowAtlasPixelSize;
        ShadowTap tap = { float3(uv, 0), reference, true };
        visibility = FilterShadowQuads(f, tap);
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
    // A hit in the nearest layer skips the other three projections.
    // Once outside it, evaluate the distant layers together.
    CascadeProjection p = ProjectCascade(world, 0, 4);
    [branch] if (!p.inside)
    {
        p = ProjectCascade(world, 1, p.layer);
        [flatten] if (!p.inside)
        {
            p = ProjectCascade(world, 2, p.layer);
            [flatten] if (!p.inside)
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
    float bias = cameraFade * (2.0 * float(layer) + 1.0);
    float reference = coordinate.z + bias * 0.00006;
    float2 texel = cb_vCascadeSize * coordinate.xy + 0.5;
    float2 base = floor(texel);
    float2 f = texel - base;
    float3 uv = float3(base * cb_vCascadePixelSize, layer);
#if PS_SHADER_QUALITY_LOW
    return FilterShadowSeven(taCascades, sShadowSamplerLinear, uv, reference, f)
        * (1.0 / 7.0);
#else
    ShadowTap tap = { uv, reference, false };
    return FilterShadowQuads(f, tap);
#endif
}

#endif

#if SM_CASCADES
float CascadeVisibility(float3 world, float cameraFade)
{
    float3 coordinate;
    float2 edge;
    uint layer = SelectCascade(world, coordinate, edge);
    if (layer > 3) return 1.0;

    // Fade at the nearer of the projected XY border and the depth split.
    float width = 0.11 * (float(layer) + 1.0);
    float border = max(edge.x, edge.y);
    float extent = border + border;
    float boundary = 1.0 - max(extent, 1.0 - coordinate.z * cb_vCascadeSplits[layer]);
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
float TransparentVisibility(float3 world, float viewDepth, float nDotL)
{
    float visibility = 1.0;
    if (cb_fTransparentUseCascade != 0.0)
    {
        float cameraFade = 1.0 - viewDepth * cb_vInverseCameraRange.x;
        float cascade = CascadeVisibility(world, cameraFade);
        float fade = min(1.0, (abs(nDotL) + 0.4) * (1.0 / 0.6));
        visibility = cascade * ((3.0 + -2.0 * fade) * (fade * fade));
    }
    return saturate(visibility - CloudShadow(world));
}
#endif
#endif
