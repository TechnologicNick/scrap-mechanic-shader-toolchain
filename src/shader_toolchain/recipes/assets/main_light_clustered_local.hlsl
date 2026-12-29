struct LightAccumulation
{
    float3 maximum;
    float3 additive;
};

void AmbientLights(MaterialCluster cluster, DeferredSurface surface, inout LightAccumulation lights)
{
    float fade = 1.0 - saturate((1.0 / 0.15) * surface.cameraRange);
    uint words = cluster.header & 0xffu;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits);
            float3 offset = cb_arrAmbient[id].vPosition - surface.viewPosition;
            float radius = saturate(length(offset) * cb_arrAmbient[id].fRcpRadius);
            float facing = dot(normalize(offset), surface.normal) * 0.5 + 0.5;
            float radiusSquared = radius * radius;
            float falloff = (1.0 - radiusSquared * radiusSquared) * surface.materialVisibility;
            float intensity = cb_arrAmbient[id].fIntensity * falloff * fade * facing;
            float3 color = cb_arrAmbient[id].vColor * surface.albedo.rgb;
            lights.maximum = max(lights.maximum, color * intensity);
        }
    }
}

// Point and spot lights share a soft diffuse wrap near the source. RGB is
// stored in the upper three bytes. The low byte contains flags and cookie ID.
float DiffuseWrap(float facing, float radius)
{
    float ramp = max(0.0, radius - 0.1) * 1.11111116;
    float2 curve = (ramp * ramp) * float2(0.275362313, -0.38) + float2(0.724637687, 0.38);
    return max(0.0, facing * curve.x + curve.y);
}

void AddLocalLight(DeferredSurface surface, float3 direction, float facing,
                   float radius, float intensity, float visibility, uint packed,
                   inout LightAccumulation lights)
{
    float diffuse = DiffuseWrap(facing, radius);
    float3 rgb = float3(packed >> 24, (packed >> 16) & 255, (packed >> 8) & 255) / 255.0;
#if PS_SHADER_QUALITY_HIGH
    LightSample light;
    light.direction = direction;
    light.facing = facing;
    light.visibility = visibility;
    light.intensity = intensity;
    light.diffuse = diffuse;
    light.rawColor = rgb * intensity;
    light.color = rgb * (intensity * diffuse);
    float3 color = ShadeProfileLight(surface, light);
#else
    intensity *= diffuse;
    float3 color = ShadeSimpleLight(surface, direction, intensity, rgb * intensity);
#endif
    if (packed & 1u)
        lights.additive += max(0.0, color);
    else
        lights.maximum = max(lights.maximum, color);
}

void PointLights(MaterialCluster cluster, DeferredSurface surface, inout LightAccumulation lights)
{
    uint words = cluster.header & 0xff00u;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits) - 256;
            float3 offset = cb_arrPoint[id].vPosition - surface.viewPosition;
            float distance = length(offset);
            float3 direction = offset / max(0.001, distance);
            float facing = dot(direction, surface.normal);
            if (!(surface.profile == 0 && facing < -0.25))
            {
                float radius = saturate(distance * cb_arrPoint[id].fRcpRadius);
                float fade = 1.0 - pow(max(0.01, radius), cb_arrPoint[id].fFalloffFactor);
                float intensity = cb_arrPoint[id].fIntensity * fade * surface.materialVisibility;
                intensity = min(cb_arrPoint[id].fMaxIntensity, intensity);
                AddLocalLight(surface, direction, facing, radius, intensity,
                              surface.materialVisibility, cb_arrPoint[id].uColor, lights);
            }
        }
    }
}

float SpotCookie(uint layer, float2 uv, float2 gradient, float cone)
{
    float3 coordinate = float3(uv + cb_cookies[layer].vScroll, layer);
#if PS_FLOW_COOKIE
    float phaseA = cb_cookies[layer].fFlowA;
    float phaseB = cb_cookies[layer].fFlowB;
    if (phaseB != phaseA)
    {
        float2 flow = taCookiesFlow.SampleGrad(LinearWrapWrap_s, coordinate, gradient.x, gradient.y);
        flow = flow * 2.0 - 1.0;
        float3 a = float3(coordinate.xy - flow * phaseA, layer);
        float3 b = float3(coordinate.xy - flow * phaseB, layer);
        float first = taCookies.SampleGrad(LinearWrapWrap_s, a, gradient.x, gradient.y);
        float second = taCookies.SampleGrad(LinearWrapWrap_s, b, gradient.x, gradient.y);
        cone *= lerp(first, second, cb_cookies[layer].fFlowBlend);
    }
    else
#endif
        cone *= taCookies.SampleGrad(LinearWrapWrap_s, coordinate, gradient.x, gradient.y);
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
    float visibility = tShadowAtlas.SampleCmpLevelZero(sShadowSamplerLinear_s, atlasUv, reference);
#else
    float visibility = FilterSpot(atlasUv, reference, depth);
#endif
#if PS_SSS
    // Each light indexes its visibility channel from the upscaled shadow mask.
    float mask = screenShadows[cb_arrSpot[id].uSSSIndex];
    visibility = min(lerp(mask, 1.0, cb_arrSpot[id].fSSSMask), visibility);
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
        uint cookie = (cb_arrSpot[id].uColor >> 4) & 15u;
        float4 clip = mul(cb_arrSpot[id].xClip, float4(neighbor, 1));
        float2 gradient = uv - ((clip.xy / clip.w) * 0.5 + 0.5);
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
    if (surface.profile == 0 && facing < -0.25) return;

    float visibility = SpotVisibility(id, surface, neighbor, facing, cone, screenShadows);
    if (visibility > 0.0)
    {
        float fade = 1.0 - pow(max(0.01, radius), cb_arrSpot[id].fFalloffFactor);
        float intensity = cb_arrSpot[id].fIntensity * fade * visibility;
        intensity = min(cb_arrSpot[id].fMaxIntensity, intensity);
        AddLocalLight(surface, direction, facing, radius, intensity,
                      visibility, cb_arrSpot[id].uColor, lights);
    }
}

void SpotLights(MaterialCluster cluster, DeferredSurface surface, inout LightAccumulation lights)
{
    float4 screenShadows = 1.0;
#if PS_SSS
    if (cluster.header & cb_cluster.uSSMask)
        screenShadows = tSSS.Load(surface.pixel);
#endif
    float3 world = surface.worldPosition;
    float3 neighbor = world + ddx_coarse(world) + ddy_coarse(world);
    uint words = cluster.header & 0xff0000u;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits) - 512;
            ShadeSpot(id, surface, neighbor, screenShadows, lights);
        }
    }
}
