#if VS_CLUSTER_LIGHT
struct ParticleLights
{
    float3 strongest;
    float3 additive;
    float3 direction;
};

// The high three bytes store RGB. Bit zero selects independent addition
// instead of the channel-wise maximum used for ambient illumination.
float3 LightBytes(uint packed)
{
    return float3(packed >> 24, (packed >> 16) & 255, (packed >> 8) & 255);
}

void BlendParticleLight(uint packed, float3 color, inout float3 strongest, inout float3 additive)
{
    if (packed & 1u)
        additive += max(color, 0.0);
    else
        strongest = max(strongest, color);
}

// Point lights start the additive sum. Spotlights continue it below.
float3 ParticlePointLights(MaterialCluster cluster, float3 view, float3 normal,
                           float wrap, inout ParticleLights lights)
{
    float3 additive = 0.0;
    uint words = cluster.header & 0xff00u;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits) - 256;
            float3 direction;
            float intensity = PointIntensity(id, view, direction);
            float facing = saturate(dot(direction, normal) * 0.75 + wrap);
            uint packed = cb_arrPoint[id].uColor;
            float3 color = LightBytes(packed) * intensity * facing / 255.0;
            BlendParticleLight(packed, color, lights.strongest, additive);
            lights.direction += direction * intensity * facing;
        }
    }
    return additive;
}

#if VS_SHADOWS
float ParticleSpotVisibility(uint id, float3 world)
{
    float4 clip = mul(cb_arrSpot[id].xClip, float4(world, 1));
    float3 projection = clip.xyz / clip.w;
    float2 uv = projection.xy * 0.5 + 0.5;
    float2 scale = float2(cb_cluster.fShadowAtlasAspect, 1) * cb_arrSpot[id].shadowProps.fScale;
    uv = uv * scale + cb_arrSpot[id].shadowProps.vPosition;
    float4 taps = tShadowAtlas.GatherCmp(sShadowSamplerLinear, uv, projection.z);
    return min(1.0, dot(taps, 0.25) + cb_arrSpot[id].shadowProps.fFade);
}
#endif

void ParticleSpotLights(MaterialCluster cluster, float3 view, float3 normal,
                        float wrap, float3 world, bool shadows, inout ParticleLights lights)
{
    uint words = cluster.header & 0xff0000u;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits) - 512;
            uint packed = cb_arrSpot[id].uColor;
            float3 rgb = LightBytes(packed) / 255.0;
            float3 offset = cb_arrSpot[id].vPosition - view;
            float distance = length(offset);
            float3 direction = offset / max(0.001, distance);
            float facing = saturate(dot(direction, normal) * 0.75 + wrap);
            float radius = saturate(distance * cb_arrSpot[id].fRcpRange);
            float fade = 1.0 - pow(max(0.01, radius), cb_arrSpot[id].fFalloffFactor);
            float cone = dot(cb_arrSpot[id].vForward, -direction);
            cone = saturate(cone * cb_arrSpot[id].fCutoffScale + cb_arrSpot[id].fCutoffOffset);
#if VS_SHADOWS
            if (shadows ? cb_arrSpot[id].shadowProps.fScale != 0.0 : false)
                cone *= ParticleSpotVisibility(id, world);
#endif
            float intensity = min(cb_arrSpot[id].fMaxIntensity, fade * cb_arrSpot[id].fIntensity * cone);
            float3 color = rgb * intensity * facing;
            BlendParticleLight(packed, color, lights.strongest, lights.additive);
            lights.direction += direction * intensity * facing;
        }
    }
}

void IlluminateParticle(float2 screen, float3 view, float3 normal, float translucency,
                        float3 world, bool shadows, inout ParticleVaryings output)
{
    float range = -view.z * cb_vInverseCameraRange.x;
    float depth = max(-view.z, cb_cluster.fClusterNear);
    float t = saturate(range * cb_fCameraLightInvRange);
    float intensity = (1.0 - t) * cb_fCameraLightIntensity;
    float3 direction = lerp(float3(0, 0, 1), normalize(-view), t * t);
    float facing = dot(normal, direction) * 0.75 + 0.25;
    ParticleLights lights;
    lights.strongest = max(output.light, cb_vCameraLightColor * intensity * facing);
    lights.additive = 0.0;
    lights.direction = direction * intensity * facing;
#if NORMALS
    lights.direction = output.lightDirection + lights.direction;
#endif

    if (depth < cb_cluster.fClusterMaxFarLights)
    {
        MaterialCluster cluster = FindClusterByUv(clamp(screen, 0.0, 0.999), depth);
        AmbientLights(cluster, view, normal, -view.z, lights.strongest);
        float wrap = translucency + 0.25;
        lights.additive = ParticlePointLights(cluster, view, normal, wrap, lights);
        ParticleSpotLights(cluster, view, normal, wrap, world, shadows, lights);
    }
    float3 light = saturate(lights.strongest) + lights.additive;
    float horizon = 1.0 - dot(light, 1.0);
    output.light = light + cb_vParticleHorizonLight * (horizon * horizon);
#if NORMALS
    output.lightDirection = normalize(lights.direction + normal * 0.001);
#endif
}
#endif
