// Half-resolution indirect lighting. RGB carries the environment contribution
// and alpha carries ambient visibility. The third target has one channel per
// screen-space shadow and disappears when PS_SSS_COUNT is zero.
struct IndirectLight
{
    float4 colorAo : SV_Target0;
    float hitCache : SV_Target1;
#if PS_SSS_COUNT
    ScreenShadows shadows : SV_Target2;
#endif
};

#if SM_INDIRECT_AO || PS_SSS_COUNT || PS_REFLECTION
struct IndirectSample
{
    IndirectSurface surface;
#if PS_REFLECTION
    IndirectMaterial material;
#endif
#if SM_SCREEN_GI
    ScreenGi gi;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT
    bool near;
    bool lit;
#endif
};

IndirectSample PrepareIndirectSample(float2 screenUv, float2 scaledUv, uint2 pixel, float depth)
{
    IndirectSample result = (IndirectSample)0;
    result.surface = ReadIndirectSurface(screenUv, scaledUv, pixel, depth);
#if SM_SCREEN_GI
    result.gi.history = ReprojectGi(result.surface);
#endif
#if PS_REFLECTION
    result.material.diffuse = tDiffuse.Load(int3(pixel, 0));
#endif
#if SM_INDIRECT_AO || PS_REFLECTION
    result.surface.view = normalize(result.surface.position);
#endif
#if PS_REFLECTION
    result.surface.reflected = reflect(result.surface.view, result.surface.normal);
#endif
#if SM_SCREEN_GI
    result.surface.facing = dot(result.surface.normal, -result.surface.view);
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT || SM_SCREEN_GI
    result.surface.depthFade = saturate(depth * 0.002);
    result.surface.fadeSquared = result.surface.depthFade * result.surface.depthFade;
#endif
#if PS_SSS_COUNT
    result.surface.visibility = 1.0 - result.surface.fadeSquared;
#endif

    // A shadow footprint covers a quad. Probe lighting uses the first tag
    // and the material response at the selected full-resolution texel.
#if PS_REFLECTION || PS_SSS_COUNT
    uint4 tags = DecodeMaterialQuad(tMaterial.GatherAlpha(PointClampClamp, scaledUv));
    uint4 models = tags & MATERIAL_MODEL_MASK;
#endif
#if PS_SSS_COUNT
    result.surface.clutter = any(models == MODEL_CLUTTER);
#endif
#if PS_REFLECTION
    result.material.tag = tags.x;
    result.material.metal = models.x == MODEL_METAL;
    result.material.terrain = models.x == MODEL_VOXEL_TERRAIN;
#endif
    float4 response = tMaterial.Load(int3(pixel, 0));
#if SM_SCREEN_GI
    result.gi.deferred = response.w >= WATER_REFLECTION_TAG;
    bool lit = !result.gi.deferred;
#else
    bool lit = response.w < WATER_REFLECTION_TAG;
#endif
#if PS_REFLECTION
    result.material.specular = response.x;
    result.material.matte = 1.0 - result.material.specular;
    result.material.roughness = 1.0 - response.y;
    result.material.lit = lit;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT
    result.near = depth < 500.0;
#endif
#if SM_SCREEN_GI
    result.gi.traceEnabled = depth < cb_hdr.fMaxDepth;
    float gloss = IndirectShininess(result.material.specular, result.material.roughness);
    result.gi.water = response.w == WATER_REFLECTION_TAG;
    result.gi.response = GiMaterialResponse(gloss, depth);
    result.gi.spread = GiSpread(result.gi.history, result.gi.response);
    result.surface.spatialNoise = result.surface.noise;
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT || SM_SCREEN_GI
    result.surface.noise = frac(cb_fTime * 0.1 + result.surface.noise) - 0.5;
    result.surface.jitter = abs(result.surface.noise) + abs(result.surface.noise);
#endif
#if PS_REFLECTION
    result.surface.worldNormal = mul((float3x3)viewToWorld, result.surface.normal);
#endif
#if SM_INDIRECT_AO || PS_SSS_COUNT
    result.surface.mip = SelectAoMip(scaledUv, depth);
    result.lit = lit;
#endif
    return result;
}
#endif

IndirectLight mainPS(float4 position : SV_Position0, float2 uv : UV0, float2 screenUv : UNSCALED_UV0)
{
    IndirectLight light;
    light.colorAo = float4(0.0, 0.0, 0.0, 1.0);
    light.hitCache = 1.0;
#if PS_SSS_COUNT
    light.shadows = 1.0;
#endif

    // Mip 1 stores the half-resolution depth. Address the associated
    // full-resolution normal, material and diffuse texels at even pixels.
    float2 scaledUv = screenUv * cb_settings.vRenderScale;
    float2 halfPixel = float2(uint2(scaledUv * float2(cb_settings.vuSize)));
    uint2 pixel = uint2(halfPixel + halfPixel);
    float depth = tHzb.Load(int3(pixel >> 1, 1));
    if (depth >= cb_vNearFarViewCorner.y - 1.0)
        return light;

#if SM_INDIRECT_AO || PS_SSS_COUNT || PS_REFLECTION
    IndirectSample lighting = PrepareIndirectSample(screenUv, scaledUv, pixel, depth);
    IndirectSurface surface = lighting.surface;
#if PS_REFLECTION
    IndirectMaterial material = lighting.material;
#endif
#if SM_SCREEN_GI
    ScreenGi gi = lighting.gi;
#endif
    // x feeds the output alpha, y controls the screen-space bounce.
    float2 visibility = 1.0;
#if SM_INDIRECT_AO
    if (lighting.near && lighting.lit)
    {
#if SM_SCREEN_GI
        visibility = HorizonVisibility(surface, gi.spread);
#else
        visibility = HorizonVisibility(surface, 1.0);
#endif
    }
#endif

#if SM_INDIRECT_CLUSTER
    surface.cluster = FindClusterByUv(screenUv, depth);
#endif
#if PS_SSS_COUNT
    if (lighting.near && lighting.lit)
        light.shadows = ScreenShadowVisibility(surface);
#if !PS_CASCADE
    light.shadows = light.shadows * light.shadows * light.shadows;
#endif
    light.shadows = lerp(1.0, light.shadows, cb_settings.fInvSSGIKillSwitch);
#endif

#if PS_REFLECTION
    float4 environment = EvaluateEnvironment(surface, material,
#if SM_SCREEN_GI
                                             gi,
#endif
                                             visibility, light.hitCache);
    light.colorAo.rgb = environment.rgb;
#endif
    light.colorAo.a = visibility.x;
#if PS_PROBE_GI && SM_INDIRECT_AO
    float distanceFade = 1.0 - saturate((surface.distance - 1.0) * 0.02);
    float probeAo = max(distanceFade, (1.0 - environment.w) * 0.8 + 0.2);
    light.colorAo.a = min(light.colorAo.a, lerp(probeAo, 1.0, material.diffuse.a));
#endif
#endif
    return light;
}
