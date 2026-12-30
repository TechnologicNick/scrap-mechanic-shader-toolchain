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

UpscaledLight UpscaleLighting(uint2 pixel, float2 screenUv, float2 uv, float depth)
{
    UpscaledLight light = (UpscaledLight)0;
    light.indirectAo.w = 1.0;
    light.cascade = 1.0;
#if PS_INDIRECT
    FilterCross(pixel, depth, light);
#elif SM_UPSCALE_FILTER
    if (depth < 499.9)
        FilterCross(pixel, depth, light);
#endif

    float2 corner = ViewPlane(screenUv);
    float3 view = PositionAtDepth(corner, depth);
    float3 world = mul(viewToWorld, float4(view, 1)).xyz;

#if PS_CASCADE
    SunReceiver receiver = ReadSunReceiver(pixel, corner, view, world, depth);
#if PS_SSS
    float2 coverage = SunCoverage(light.shadows.x, receiver.depth, depth);
    float transmission = coverage.y;
    light.blocked = coverage.x;

    // A fully blocked pixel skips the shadow map. Keep neutral cascade
    // visibility for history and use zero sun for contact occlusion.
    float2 sun = float2(1.0, 0.0);
    [branch] if (transmission > 0.01)
        sun = SunVisibility(receiver).xx;
    light.cascade = sun.x;
#if PS_AO
    light.indirectAo.w -= ContactOcclusion(transmission, sun.y, receiver.depth);
#endif
#else
    [branch] if (dot(receiver.normal, cb_vDirectionalLightDirectionView) < 0.33)
        light.cascade = SunVisibility(receiver);
    else
        light.cascade = 0.0;
#endif
#endif

#if SM_UPSCALE_HISTORY
    float4 clip = mul(cb_xPrevWorldToViewProjection, float4(world, 1));
    if (all(abs(clip.xy) < clip.w))
    {
        UpscaleHistory history = ReadUpscaleHistory(uv, clip, view, depth, light.shininess);
#if SM_UPSCALE_VISIBILITY
        float2 current = float2(light.indirectAo.w, light.cascade);
        float2 weight = OcclusionWeights(history, current, depth);
#endif
#if PS_SSS
        float shadowWeight = ScreenShadowWeight(history, light.blocked);
        light.shadows = lerp(light.shadows, history.shadows, shadowWeight);
#endif
#if SM_UPSCALE_VISIBILITY
        float2 resolved = lerp(current, history.occlusion, weight);
#if SM_UPSCALE_AO
        light.indirectAo.w = resolved.x;
#endif
#if !PS_DISABLE_CASCADE_TEMPORAL
        light.cascade = resolved.y;
#endif
#endif
#if PS_INDIRECT
        light.indirectAo.xyz = ResolveIndirect(light.indirectAo.xyz, light.shininess, history);
#endif
    }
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
