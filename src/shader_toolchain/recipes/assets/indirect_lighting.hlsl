struct IndirectLight
{
    float4 colorAo;
    float hitCache;
#if PS_SSS_COUNT
    ScreenShadows shadows;
#endif
};

IndirectLight EvaluateIndirectLight(float2 screenUv, float2 scaledUv, uint2 pixel, float depth)
{
    IndirectLight light;
    light.colorAo = float4(0.0, 0.0, 0.0, 1.0);
    light.hitCache = 1.0;
#if PS_SSS_COUNT
    light.shadows = 1.0;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT || PS_REFLECTION
    float4 material = tMaterial.Load(int3(pixel, 0));
    IndirectSurface surface = ReadIndirectSurface(screenUv, scaledUv, pixel, depth);
#endif
#if SM_SCREEN_GI
    bool deferred = material.w >= 240.0 / 255.0;
    GiHistory history = ReprojectGi(surface, ProbeShininess(material.xy));
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT
#if SM_SCREEN_GI
    if (!deferred && depth < 500.0)
#else
    if (material.w < 240.0 / 255.0 && depth < 500.0)
#endif
    {
#if SM_INDIRECT_AO
#if SM_SCREEN_GI
        light.colorAo.a = HorizonVisibility(surface, history.spread);
#else
        light.colorAo.a = HorizonVisibility(surface, 1.0);
#endif
#endif
#if PS_SSS_COUNT
        light.shadows = ScreenShadowVisibility(surface);
#endif
    }
#endif
#if PS_SSS_COUNT
#if !PS_CASCADE
    light.shadows = light.shadows * light.shadows * light.shadows;
#endif
    light.shadows = lerp(1.0, light.shadows, cb_settings.fInvSSGIKillSwitch);
#endif
#if PS_REFLECTION
    float4 diffuse = tDiffuse.Load(int3(pixel, 0));
    uint tag = uint(tMaterial.GatherAlpha(PointClampClamp_s, scaledUv).x * 255.0 + 0.5);
    float4 environment = EvaluateEnvironment(surface, material, diffuse.rgb, tag,
#if SM_SCREEN_GI
                                             history, deferred,
#endif
                                             light.colorAo.a, light.hitCache);
    light.colorAo.rgb = environment.rgb;
#if PS_PROBE_GI && SM_INDIRECT_AO
    float distanceFade = 1.0 - saturate((length(surface.position) - 1.0) * 0.02);
    float probeAo = max(distanceFade, (1.0 - environment.w) * 0.8 + 0.2);
    light.colorAo.a = min(light.colorAo.a, lerp(probeAo, 1.0, diffuse.a));
#endif
#endif
    return light;
}
