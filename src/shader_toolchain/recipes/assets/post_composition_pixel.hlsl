struct CompositionOutput
{
    float3 color : SV_Target0;
    float depthHistory : SV_Target1;
};

float3 ReconstructViewPosition(float2 uv, float depth)
{
    float2 screen = uv * float2(1.0, -1.0) + float2(0.0, 1.0);
    float2 corner = cb_vNearFarViewCorner.zw * (screen * 2.0 - 1.0);
#if ORTHO
    return float3(corner + cb_vViewTranslate, -depth);
#else
    return float3(corner * depth, -depth);
#endif
}

#if PS_CASCADE
float CascadeOcclusion(float2 cascade, uint materialFlags)
{
    float farAo = clamp(cascade.y, 0.3, 1.0);
    float scale = (materialFlags == 1 || materialFlags == 2) ? 1.25 : 1.0;
    float base = farAo * scale;
    return saturate(cascade.x * (1.0 - base) + base);
}
#endif

float3 EvaluateReflection(int3 pixel, float3 viewPosition, float4 material)
{
#if PS_REFLECTION_MULTI
    // Materials above the last reflection profile skip indirect lighting.
    if (!(material.w < 240.0 / 255.0))
        return 0.0;
#endif
    float3 normal = DecodeOctNormal(tNor.Load(pixel));
#if PS_REFLECTION_MULTI
    float3 reflection = tIndirect.Load(pixel);
#else
    float3 viewDirection = normalize(-viewPosition);
    float3 reflected = mul((float3x3)viewToWorld, reflect(-viewDirection, normal));
    float3 reflection = taReflection.SampleLevel(
        LinearMirrorMirror_s, float3(ProbeUv(reflected), 0), ProbeLod(material.y)).rgb * material.x;
#endif
#if PS_CASCADE
    float daylightFloor = (1.0 - cb_fTodFactor) * 0.25 + 0.75;
    float cascade = tCascadeAo.Load(pixel).y;
    reflection *= saturate(cascade * (1.0 - daylightFloor) + daylightFloor);
#endif
#if PS_REFLECTION_MULTI
    float upward = normal.z * 0.5 + 0.5;
    upward *= upward;
    upward *= upward;
    upward *= upward;
    reflection *= upward * 0.5 + 0.75;
#endif
    return reflection;
}

#if PS_UNDER_WATER_FOG
float3 WaterCaustics(int3 pixel, float3 world, float height, float3 directLight)
{
    float3 normal = DecodeOctNormal(tNor.Load(pixel));
    float3 worldNormal = normalize(mul((float3x3)viewToWorld, normal));
    float lightDistance = cb_vDirectionalLightToWaterWorld.z > 1.1920929e-7
        ? (height - world.z) / cb_vDirectionalLightToWaterWorld.z : 0.0;
    float3 bands;
    float pattern = WaterCausticPattern(world, lightDistance, 0.005, bands);
    float caustics = pow(pattern, bands.y);
    caustics *= (1.0 - bands.z) * (cb_fDirectionalLightIntensity * 0.0500000119 + 0.25);
    float facing = saturate(dot(worldNormal, -cb_vDirectionalLightDirectionWorld) * 0.6 + 0.4);
    return directLight * caustics * facing;
}
#endif

CompositionOutput mainPS(float4 position : SV_Position, float2 uv : UNSCALED_UV0)
{
    int3 pixel = int3(uint2(uv * float2(cb_vuViewportSize)), 0);
    float4 material = tMat.Load(pixel);
    float glow = tDif.Load(pixel).a;
    float3 directLight = tLight.Load(pixel);
    float3 view = ReconstructViewPosition(uv, tHzb.Load(pixel));
    float3 world = mul(viewToWorld, float4(view, 1.0)).xyz;
    float distance = length(view);

#if PS_REFLECTION_OFF
    float3 lit = directLight + material.x * (1.0 - glow) * 0.125;
#else
    float3 lit = directLight + EvaluateReflection(pixel, view, material) * (1.0 - glow);
#endif
#if PS_CASCADE
    float2 cascade = tCascadeAo.Load(pixel);
    uint flags = uint(material.w * 255.0 + 0.5) & 7;
    if (flags != 1)
        lit *= CascadeOcclusion(cascade, flags);
#endif

#if PS_UNDER_WATER_FOG
    float2 waterUv = world.xy / cb_fWaterMapPatchSize;
    float height = tWaterHeight.SampleLevel(PointWrapWrap_s, waterUv, 0.0)
        * cb_fWaterHeightScale + cb_fWaterSurface;
    uint fogLayer = uint(world.z < height);
    if (fogLayer)
    {
        float3 caustics = WaterCaustics(pixel, world, height, directLight);
#if PS_CASCADE
        caustics *= max(0.3, cascade.y);
#endif
        lit += caustics;
    }
#else
    const uint fogLayer = 0;
#endif

    float4 fog = LayerFog(world.z, distance, fogLayer);
    CompositionOutput output;
    output.color = ApplyGlowFog(lit, glow, distance, fog);
    output.depthHistory = min(0.5, glow * 0.5);
    return output;
}
