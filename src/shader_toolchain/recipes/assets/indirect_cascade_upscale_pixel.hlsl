// Reconstruct full-resolution indirect light, ambient visibility and shadows.
// The render targets are independent. In particular a shadow-only pass keeps
// slot 2 even when neither slot 0 nor slot 1 is bound.
struct UpscaleTargets
{
#if PS_CASCADE || PS_AO
    float2 occlusion : SV_Target0;
#endif
#if PS_INDIRECT
    float3 indirect : SV_Target1;
#endif
#if PS_SSS
    float4 shadows : SV_Target2;
#endif
};

#if PS_CASCADE
float SunVisibility(float3 normal, float3 world, float depth)
{
    float cameraFade = 1.0 - depth * cb_vInverseCameraRange.x;
    float shadow = CascadeVisibility(world, cameraFade);
    float facing = dot(normal, -cb_vDirectionalLightDirectionView);
    return saturate(smoothstep(-0.4, 0.2, facing) * shadow);
}
#endif

UpscaledLight UpscaleLighting(uint2 pixel, float2 screenUv, float2 uv, float depth)
{
    UpscaledLight light = (UpscaledLight)0;
    light.indirectAo.w = 1.0;
    light.cascade = 1.0;
#if SM_UPSCALE_FILTER
#if PS_INDIRECT
    FilterCross(pixel, depth, light);
#else
    if (depth < 499.9)
        FilterCross(pixel, depth, light);
#endif
#endif

    float3 view = ReconstructViewPosition(screenUv, depth);
    float3 world = mul(viewToWorld, float4(view, 1)).xyz;
#if PS_CASCADE
    float3 normal = DecodeOctNormal(tNormal.Load(int3(pixel, 0)));
#if PS_CASCADE_FROM_DEPTH
    float deviceDepth = tDepth.Load(int3(pixel, 0));
    float shadowDepth = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + deviceDepth);
    float3 shadowView = ReconstructViewPosition(screenUv, shadowDepth);
    float3 shadowWorld = mul(viewToWorld, float4(shadowView, 1)).xyz;
#else
    float shadowDepth = depth;
    float3 shadowWorld = world;
#endif
#if PS_SSS
    bool useSurface = shadowDepth < 499.9;
#if PS_CASCADE_FROM_DEPTH
    useSurface = useSurface && shadowDepth >= depth;
#endif
    // The packed path computes both components in a single vector MAD.
#if PS_AO && !PS_INDIRECT
    float2 coverage = float2(1.0 - light.shadows.x, light.shadows.x);
#else
    float2 coverage = lerp(float2(1.0, 0.0), float2(0.0, 1.0), light.shadows.x);
#endif
    coverage = useSurface ? coverage : float2(0.0, 1.0);
    float transmission = coverage.y;
    light.blocked = coverage.x;
    float visibility = 0.0;
    if (transmission > 0.01)
    {
        visibility = SunVisibility(normal, shadowWorld, shadowDepth);
        light.cascade = visibility;
    }
#if PS_AO
    float amount = (saturate((shadowDepth - 4.0) * 0.001) * 0.25 + 0.075) * 0.5;
    float influence = (1.0 - visibility) * amount + amount;
    light.indirectAo.w -= (1.0 - min(transmission, visibility)) * influence;
#endif
#else
    if (dot(normal, cb_vDirectionalLightDirectionView) < 0.33)
        light.cascade = SunVisibility(normal, shadowWorld, shadowDepth);
    else
        light.cascade = 0.0;
#endif
#endif
#if SM_UPSCALE_HISTORY
    ResolveHistory(uv, view, world, light);
#endif
#if PS_CASCADE && PS_SSS
    light.cascade = min(light.shadows.x, light.cascade);
#endif
    return light;
}

UpscaleTargets mainPS(float4 position : SV_Position0, float2 uv : UV0, float2 screenUv : UNSCALED_UV0)
{
    uint2 pixel = uint2(float2(cb_vuViewportSize) * screenUv);
    float depth = tHzb.Load(int3(pixel, 0));
    UpscaleTargets output;
    if (depth >= cb_vNearFarViewCorner.y - 1.0)
    {
#if PS_CASCADE || PS_AO
        output.occlusion = 1.0;
#endif
#if PS_INDIRECT
        output.indirect = 0.0;
#endif
#if PS_SSS
        output.shadows = 1.0;
#endif
        return output;
    }

#if PS_AO || PS_SSS || PS_INDIRECT || PS_CASCADE
    UpscaledLight light = UpscaleLighting(pixel, screenUv, uv, depth);
#endif
#if PS_CASCADE || PS_AO
    output.occlusion = float2(light.indirectAo.w, light.cascade);
#endif
#if PS_INDIRECT
    output.indirect = light.indirectAo.xyz;
#endif
#if PS_SSS
    output.shadows = light.shadows;
#endif
    return output;
}
