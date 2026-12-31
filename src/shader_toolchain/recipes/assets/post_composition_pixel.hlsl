struct CompositionOutput
{
    float3 color : SV_Target0;
    float depthHistory : SV_Target1;
};

#if PS_CASCADE
float CascadeOcclusion(float2 cascade, bool vegetation)
{
    float visibility = clamp(cascade.y, 0.3, 1.0);
    float scale = vegetation ? 1.25 : 1.0;
    float base = visibility * scale;
    return saturate(cascade.x * (1.0 - base) + base);
}
#endif

struct CompositionSurface
{
    float glow;
    float3 direct;
    float3 normal;
    float nonEmissive;
    float3 view;
    float3 world;
    float3 viewDirection;
    float roughness;
    float specular;
    float tag;
#if PS_CASCADE
    float2 cascade;  // X is AO, Y is sun visibility.
    bool foliage;
    bool vegetation;
#endif
};

float3 EvaluateReflection(int3 pixel, CompositionSurface surface)
{
#if PS_REFLECTION_MULTI
    // Materials above the last reflection profile skip indirect lighting.
    if (!(surface.tag < WATER_REFLECTION_TAG))
        return 0.0;
#endif
#if PS_CASCADE
    float daylightFloor = (1.0 - cb_fTodFactor) * 0.25 + 0.75;
#endif
#if PS_REFLECTION_MULTI
    float3 reflection = tIndirect.Load(pixel);
#else
    float3 reflected = mul((float3x3)viewToWorld, reflect(-surface.viewDirection, surface.normal));
    float mip = ProbeLodFromRoughness(surface.roughness);
    float3 reflection = taReflection.SampleLevel(
        LinearMirrorMirror, float3(ProbeUv(reflected), 0), mip).rgb * surface.specular;
#endif
#if PS_CASCADE
    reflection *= saturate(surface.cascade.y * (1.0 - daylightFloor) + daylightFloor);
#endif
#if PS_REFLECTION_MULTI
    // The eighth power favors surfaces facing the camera in view space.
    float facing = surface.normal.z * 0.5 + 0.5;
    facing *= facing;
    facing *= facing;
    facing *= facing;
    reflection *= facing * 0.5 + 0.75;
#endif
    return reflection;
}

#if PS_UNDER_WATER_FOG
float3 WaterCaustics(float3 normal, float3 world, float height, float3 directLight)
{
    float3 worldNormal = normalize(mul((float3x3)viewToWorld, normal));
    float2 flow = WaterFlow(world);
    float lightDistance = WaterLightDistance(height, world.z);
    float3 bands;
    float pattern = WaterCausticPattern(flow, lightDistance, 0.005, bands);
    float caustics = pow(pattern, bands.y);
    float strength = lerp(0.25, 0.30, cb_fDirectionalLightIntensity);
    caustics *= (1.0 - bands.z) * strength;
    float facing = saturate(dot(worldNormal, -cb_vDirectionalLightDirectionWorld) * 0.6 + 0.4);
    return caustics * directLight * facing;
}
#endif

CompositionSurface ReadCompositionSurface(int3 pixel, float2 uv)
{
    CompositionSurface surface;
    surface.glow = tDif.Load(pixel).a;
    float2 encodedNormal = tNor.Load(pixel);
    float4 material = tMat.Load(pixel);
    surface.direct = tLight.Load(pixel);
#if PS_CASCADE
    surface.cascade = tCascadeAo.Load(pixel);
#endif

    surface.nonEmissive = 1.0 - surface.glow;
    surface.specular = material.x;
    surface.tag = material.w;
    surface.normal = DecodeOctNormal(encodedNormal);
    surface.roughness = 1.0 - material.y;
#if PS_CASCADE
    uint model = MaterialModel(DecodeMaterialTag(surface.tag));
    surface.foliage = model == MODEL_FOLIAGE;
    surface.vegetation = surface.foliage || model == MODEL_CLUTTER;
#endif

    surface.view = ReconstructViewPosition(uv, tHzb.Load(pixel));
    surface.viewDirection = normalize(-surface.view);
    surface.world = mul(viewToWorld, float4(surface.view, 1.0)).xyz;
    return surface;
}

CompositionOutput mainPS(float4 position : SV_Position, float2 uv : UNSCALED_UV0)
{
    int3 pixel = int3(uint2(uv * float2(cb_vuViewportSize)), 0);
    CompositionSurface surface = ReadCompositionSurface(pixel, uv);

#if PS_REFLECTION_OFF
    float3 lit = surface.direct + surface.specular * surface.nonEmissive * 0.125;
#else
    float3 reflection = EvaluateReflection(pixel, surface);
    float3 lit = surface.direct + reflection * surface.nonEmissive;
#endif
#if PS_CASCADE
    // Leaves bypass ambient occlusion. Clutter uses the vegetation scale.
    lit = surface.foliage ? lit : lit * CascadeOcclusion(surface.cascade, surface.vegetation);
#endif

#if PS_UNDER_WATER_FOG
    float2 waterUv = surface.world.xy / cb_fWaterMapPatchSize;
    float height = tWaterHeight.SampleLevel(PointWrapWrap, waterUv, 0.0)
        * cb_fWaterHeightScale + cb_fWaterSurface;
    uint fogLayer = uint(surface.world.z < height);
    if (fogLayer)
    {
        float3 caustics = WaterCaustics(surface.normal, surface.world, height, surface.direct);
#if PS_CASCADE
        caustics *= max(0.3, surface.cascade.y);
#endif
        lit += caustics;
    }
#else
    const uint fogLayer = 0;
#endif

    float distance = length(surface.view);
    float4 fog = LayerFog(distance, surface.world.z, fogLayer);

    CompositionOutput output;
    output.color = ApplyGlowFog(lit, surface.glow, distance, fog);
    output.depthHistory = min(0.5, surface.glow * 0.5);
    return output;
}
