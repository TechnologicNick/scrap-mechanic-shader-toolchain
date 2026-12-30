struct LightAccumulation
{
    float3 maximum;
    float3 additive;
};

void AmbientLights(MaterialCluster cluster, DeferredSurface surface, float fade, inout LightAccumulation lights)
{
    uint words = cluster.header & 0xffu;
    while (words)
    {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits);
            float3 offset = cb_arrAmbient[id].vPosition - surface.viewPosition;
            float radius = saturate(length(offset) * cb_arrAmbient[id].fRcpRadius);
            float facing = dot(normalize(offset), surface.normal) * 0.5 + 0.5;
            float radiusSquared = radius * radius;
            float falloff = (1.0 - radiusSquared * radiusSquared) * surface.materialVisibility;
            float3 color = cb_arrAmbient[id].vColor * surface.albedo.rgb;
            float intensity = cb_arrAmbient[id].fIntensity * falloff * fade * facing;
            lights.maximum = max(lights.maximum, color * intensity);
        }
    }
}

// Point and spot lights share a soft diffuse wrap near the source.
float DiffuseWrap(float facing, float radius)
{
    float ramp = max(0.0, radius - 0.1) * 1.11111116;
    float2 curve = (ramp * ramp) * float2(0.275362313, -0.38) + float2(0.724637687, 0.38);
    return max(0.0, facing * curve.x + curve.y);
}

void AddLocalLight(DeferredSurface surface, float3 direction, float facing,
                   float diffuse, float intensity, float visibility, uint packed,
                   inout float3 maximum, inout float3 additive)
{
    float3 rgb = ScaleLightBytes(packed, 1.0 / 255.0);
#if PS_SHADER_QUALITY_HIGH
    LightSample light;
    light.direction = direction;
    light.facing = facing;
    light.occlusion = 1.0 - visibility;
    light.intensity = intensity;
    light.diffuse = diffuse;
    light.color = rgb * (intensity * diffuse);
    light.rawColor = rgb * intensity;
    float3 color = ShadeProfileLight(surface, light);
#else
    intensity *= diffuse;
    float3 radiance = rgb * intensity;
    float3 color = ShadeSimpleLight(surface, SimpleAlignment(surface, direction), intensity, radiance);
#endif
    BlendLocalLight(packed, color, maximum, additive);
}

// Point lights start the additive sum. Spotlights continue it below.
float3 PointLights(MaterialCluster cluster, DeferredSurface surface, inout float3 maximum)
{
    float3 additive = 0.0;
    uint words = cluster.header & 0xff00u;
    while (words)
    {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits) - 256;
            float3 offset = cb_arrPoint[id].vPosition - surface.viewPosition;
            float distance = length(offset);
            float3 direction = offset / max(0.001, distance);
            float facing = dot(direction, surface.normal);
            if (!(surface.model == MODEL_DEFAULT && facing < -0.25))
            {
                float radius = saturate(distance * cb_arrPoint[id].fRcpRadius);
                float diffuse = DiffuseWrap(facing, radius);
                float fade = 1.0 - pow(max(0.01, radius), cb_arrPoint[id].fFalloffFactor);
                float intensity = cb_arrPoint[id].fIntensity * fade * surface.materialVisibility;
                intensity = min(cb_arrPoint[id].fMaxIntensity, intensity);
                AddLocalLight(surface, direction, facing, diffuse, intensity,
                              surface.materialVisibility, cb_arrPoint[id].uColor, maximum, additive);
            }
        }
    }
    return additive;
}

float SpotCookie(uint layer, float2 uv, float2 gradient, float cone)
{
    float slice = layer;
    float3 coordinate = float3(uv + cb_cookies[layer].vScroll, slice);
#if PS_FLOW_COOKIE
    float phaseA = cb_cookies[layer].fFlowA;
    float phaseB = cb_cookies[layer].fFlowB;
    if (phaseA != phaseB)
    {
        float2 flow = taCookiesFlow.SampleGrad(LinearWrapWrap, coordinate, gradient.x, gradient.y);
        flow = flow * 2.0 - 1.0;
        float3 a = float3(coordinate.xy - flow * phaseA, layer);
        float3 b = float3(coordinate.xy - flow * phaseB, layer);
        float first = taCookies.SampleGrad(LinearWrapWrap, a, gradient.x, gradient.y);
        float second = taCookies.SampleGrad(LinearWrapWrap, b, gradient.x, gradient.y);
        cone *= lerp(first, second, cb_cookies[layer].fFlowBlend);
    }
    else
#endif
        cone *= taCookies.SampleGrad(LinearWrapWrap, coordinate, gradient.x, gradient.y);
    return cone;
}

#if !PS_SHADOW_QUALITY_OFF
float SpotShadow(uint id, float2 uv, float4 projected, float facing,
                 float depth, float4 screenShadows)
{
    float scale = cb_arrSpot[id].shadowProps.fScale;
    float2 size = float2(scale * cb_cluster.fShadowAtlasAspect, scale);
    float2 atlasUv = uv * size + cb_arrSpot[id].shadowProps.vPosition;
    float bias = sqrt(1.0 - facing * facing) * 0.0005 + 0.0008;
    float reference = projected.z + bias / projected.w;
#if PS_SHADER_QUALITY_LOW
    float visibility = tShadowAtlas.SampleCmpLevelZero(sShadowSamplerLinear, atlasUv, reference);
#else
    float visibility = FilterSpot(atlasUv, reference, depth);
#endif
#if PS_SSS
    // Each light indexes its visibility channel from the upscaled shadow mask.
    float mask = screenShadows[cb_arrSpot[id].uSSSIndex];
    visibility = min(visibility, lerp(mask, 1.0, cb_arrSpot[id].fSSSMask));
#endif
    return min(1.0, cb_arrSpot[id].shadowProps.fFade + visibility);
}
#endif

float SpotVisibility(uint id, DeferredSurface surface, float3 neighbor,
                     float facing, float cone, float4 screenShadows)
{
    float4 projected = mul(cb_arrSpot[id].xClip, float4(surface.worldPosition, 1));
    projected.xyz /= projected.w;
    float2 uv = projected.xy * 0.5 + 0.5;
    cone = saturate(cone * cb_arrSpot[id].fCutoffScale + cb_arrSpot[id].fCutoffOffset);
    if (cb_arrSpot[id].uColor & 0xf0u)
    {
        float4 clip = mul(cb_arrSpot[id].xClip, float4(neighbor, 1));
        float2 gradient = uv - ((clip.xy / clip.w) * 0.5 + 0.5);
        uint cookie = (cb_arrSpot[id].uColor >> 4) & 15u;
        cone = SpotCookie(cookie - 1, uv, gradient, cone);
    }
#if !PS_SHADOW_QUALITY_OFF
    if (cb_arrSpot[id].shadowProps.fScale != 0.0)
        cone *= SpotShadow(id, uv, projected, facing, surface.linearDepth, screenShadows);
#endif
    return cone * surface.materialVisibility;
}

void ShadeSpot(uint id, DeferredSurface surface, float3 neighbor, float4 screenShadows,
               inout LightAccumulation lights)
{
    float3 offset = cb_arrSpot[id].vPosition - surface.viewPosition;
    float distance = length(offset);
    float radius = distance * cb_arrSpot[id].fRcpRange;
    if (!(radius <= 1.0)) return;

    float3 direction = offset / max(0.001, distance);
    float cone = dot(-direction, cb_arrSpot[id].vForward);
    if (!(cone > 0.0)) return;

    float facing = dot(direction, surface.normal);
    if (surface.model == MODEL_DEFAULT && facing < -0.25) return;

    float visibility = SpotVisibility(id, surface, neighbor, facing, cone, screenShadows);
    if (visibility > 0.0)
    {
        float fade = 1.0 - pow(max(0.01, radius), cb_arrSpot[id].fFalloffFactor);
        float intensity = cb_arrSpot[id].fIntensity * fade * visibility;
        intensity = min(cb_arrSpot[id].fMaxIntensity, intensity);
        float diffuse = DiffuseWrap(facing, radius);
        AddLocalLight(surface, direction, facing, diffuse, intensity,
                      visibility, cb_arrSpot[id].uColor, lights.maximum, lights.additive);
    }
}

void SpotLights(MaterialCluster cluster, DeferredSurface surface, float3 neighbor, inout LightAccumulation lights)
{
#if PS_SSS
    bool hasShadows = (cluster.header & cb_cluster.uSSMask) != 0;
    float4 masks = tSSS.Load(surface.pixel);
#endif
    uint words = cluster.header & 0xff0000u;
    while (words)
    {
        float4 screenShadows = 1.0;
#if PS_SSS
        [branch] if (hasShadows)
            screenShadows = masks;
#endif
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits) - 512;
            ShadeSpot(id, surface, neighbor, screenShadows, lights);
        }
    }
}
