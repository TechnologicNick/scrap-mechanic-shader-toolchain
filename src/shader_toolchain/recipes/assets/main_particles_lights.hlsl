#if VS_CLUSTER_LIGHT
struct ParticleLight
{
    float3 direction;
    float facing;
    float fade;
};

ParticleLight EvaluateParticleLight(float3 offset, float inverseRange, float falloff,
                                    float3 normal, float wrap)
{
    ParticleLight light;
    float distance = length(offset);
    float radius = saturate(distance * inverseRange);
    light.direction = offset / max(0.001, distance);
    light.facing = saturate(dot(light.direction, normal) * 0.75 + wrap);
    light.fade = 1.0 - pow(max(0.01, radius), falloff);
    return light;
}

// Sum directions for normal mapping. RGB lights use either a per-channel
// maximum or an additive sum, as selected by the packed color's low bit.
void ParticlePointLights(MaterialCluster cluster, float3 view, float3 normal,
                         float wrap, inout float3 directionSum,
                         inout float3 strongest, inout float3 additive)
{
    uint words = cluster.header & 0xff00u;
    while (words)
    {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits) - 256;
            ParticleLight light = EvaluateParticleLight(cb_arrPoint[id].vPosition - view,
                cb_arrPoint[id].fRcpRadius, cb_arrPoint[id].fFalloffFactor, normal, wrap);
            float intensity = min(cb_arrPoint[id].fMaxIntensity, cb_arrPoint[id].fIntensity * light.fade);
            uint packed = cb_arrPoint[id].uColor;
            float3 color = ScaleLightBytes(packed, intensity) * light.facing / 255.0;
            BlendLocalLight(packed, color, strongest, additive);
            directionSum += light.direction * intensity * light.facing;
        }
    }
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
                        float wrap, float3 world, bool shadows,
                        inout float3 directionSum, inout float3 strongest, inout float3 additive)
{
    uint words = cluster.header & 0xff0000u;
    while (words)
    {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits) - 512;
            ParticleLight light = EvaluateParticleLight(cb_arrSpot[id].vPosition - view,
                cb_arrSpot[id].fRcpRange, cb_arrSpot[id].fFalloffFactor, normal, wrap);
            float cone = dot(cb_arrSpot[id].vForward, -light.direction);
            cone = saturate(cone * cb_arrSpot[id].fCutoffScale + cb_arrSpot[id].fCutoffOffset);
            uint packed = cb_arrSpot[id].uColor;
            float3 rgb = ScaleLightBytes(packed, 1.0 / 255.0);
#if VS_SHADOWS
            if (shadows ? cb_arrSpot[id].shadowProps.fScale != 0.0 : false)
                cone *= ParticleSpotVisibility(id, world);
#endif
            float intensity = min(cb_arrSpot[id].fMaxIntensity, light.fade * cb_arrSpot[id].fIntensity * cone);
            float3 color = rgb * intensity * light.facing;
            BlendLocalLight(packed, color, strongest, additive);
            directionSum += light.direction * intensity * light.facing;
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
    float3 strongest = max(output.light, cb_vCameraLightColor * intensity * facing);
    float3 additive = 0.0;
    float3 directionSum = direction * intensity * facing;
#if NORMALS
    directionSum = output.lightDirection + directionSum;
#endif

    if (depth < cb_cluster.fClusterMaxFarLights)
    {
        MaterialCluster cluster = FindClusterByUv(clamp(screen, 0.0, 0.999), depth);
        uint ambientWords = AmbientWordMask(cluster);
        AmbientLights(cluster, ambientWords, view, normal, AmbientFade(range), strongest);
        float wrap = translucency + 0.25;
        ParticlePointLights(cluster, view, normal, wrap, directionSum, strongest, additive);
        ParticleSpotLights(cluster, view, normal, wrap, world, shadows, directionSum, strongest, additive);
    }
    float3 light = saturate(strongest) + additive;
#if NORMALS
    output.lightDirection = normalize(directionSum + normal * 0.001);
#endif
    float horizon = 1.0 - dot(light, 1.0);
    output.light = light + cb_vParticleHorizonLight * (horizon * horizon);
}
#endif
