#if PS_REFLECTION_MULTI && (SM_CLUSTERED || (PS_PERM_GFORWARD && PS_REFLECTION_AS_DIFFUSE))
struct ProbeBlend
{
    float3 fallback;
    float fallbackWeight;
    float3 local;
    float localWeight;
    float coverage;
};

float ProbeBoxDistance(float3 position, float3 center, float3 extent)
{
    float3 delta = abs(center - position) - extent;
    float inside = min(0.0, max(max(delta.x, delta.y), delta.z));
    return length(max(0.0, delta)) + inside;
}

float3 ProbeExitRay(uint id, float3 world, float3 ray, float3 inverseRay)
{
    float3 toMax = (cb_reflections.vecProbes[id].vMax - world) * inverseRay;
    float3 toMin = (cb_reflections.vecProbes[id].vMin - world) * inverseRay;
    float3 exit = max(toMax, toMin);
    float distance = min(min(exit.x, exit.y), exit.z);
    return world + ray * distance - cb_reflections.vecProbes[id].vPosition;
}

// The alpha channel encodes distance to the reflected scene. Prefer hits
// inside the probe's GPU volume and close to the original reflection ray.
float LocalProbeScore(uint id, float3 world, float3 ray, float3 direction,
                      float encodedDepth, float fade, float visibilityFloor)
{
    float depth = (encodedDepth * encodedDepth) * 127.5 + 0.5;
    float3 hit = cb_reflections.vecProbes[id].vPosition + direction * depth;
    float3 delta = world - hit;
    float proximity = 1.0 - min(1.0, dot(delta, delta) * (1.0 / 4096.0));
    float distance = ProbeBoxDistance(hit, cb_reflections.vecProbes[id].vGpuPosition,
                                     cb_reflections.vecProbes[id].vGpuExtents);
    distance -= cb_reflections.vecProbes[id].fGpuMargin;
    float visibility = saturate(-distance * cb_reflections.vecProbes[id].fGpuMarginRcp);
    float alignment = dot(ray, direction) * 0.5 + 0.5;
    alignment *= alignment;
    float confidence = visibility * (proximity * proximity);
    float boost = (fade * (alignment * confidence)) * 10.0 + 1.0;
    float weight = fade * max(visibilityFloor, visibility);
    return weight * alignment * boost;
}

float3 SampleMaterialProbes(MaterialCluster cluster, float3 position, float3 reflected, float gloss)
{
    float3 world = mul(viewToWorld, float4(position, 1)).xyz;
    float3 ray = mul((float3x3)viewToWorld, reflected);
    float3 inverseRay = rcp(ray);
    float roughness = pow(abs(1.0 - gloss), 0.75);
    float lod = roughness * 5.0;
    float visibilityFloor = 1.0 - min(1.0, roughness * 0.5);
    float blur = lod - 3.0;
    float parallaxFade = 1.0 - saturate(blur + blur);

    ProbeBlend blend = (ProbeBlend)0;
    uint words = cluster.header & 0xff000000u;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits) - 768;
            float distance = ProbeBoxDistance(world, cb_reflections.vecProbes[id].vPosition,
                                             cb_reflections.vecProbes[id].vExtents);
            distance -= cb_reflections.vecProbes[id].fMargin;
            distance *= cb_reflections.vecProbes[id].fGpuEnable;
            if (distance < 0.0)
            {
                float fade = saturate(-distance * cb_reflections.vecProbes[id].fMarginRcp);
                float fallback = cb_reflections.vecProbes[id].fIsFallback;
                float weight = (fallback != 0.0 ? 1.0 : fade) * cb_reflections.vecProbes[id].fBlend;
                float parallax = cb_reflections.vecProbes[id].fParallax;
                float slot = cb_reflections.vecProbes[id].fSlotIndex;
                if (fallback == 1.0)
                {
                    float3 exit = ProbeExitRay(id, world, ray, inverseRay);
                    float3 direction = parallax == 1.0 ? exit : ray;
                    float3 uv = float3(ProbeUv(direction), slot);
                    float3 color = taReflection.SampleLevel(LinearMirrorMirror_s, uv, lod).rgb;
                    blend.fallbackWeight += weight;
                    blend.fallback += color * weight;
                }
                else
                {
                    float3 exit = ProbeExitRay(id, world, ray, inverseRay);
                    float3 direction = normalize(lerp(ray, normalize(exit), parallaxFade * parallax));
                    float3 uv = float3(ProbeUv(direction), slot);
                    float4 probe = taReflection.SampleLevel(LinearMirrorMirror_s, uv, lod);
                    float score = LocalProbeScore(id, world, ray, direction, probe.a, fade, visibilityFloor);
                    float valid = float(score > 0.0);
                    blend.localWeight += score * weight;
                    blend.coverage += weight * valid;
                    blend.local += ((weight * score) * probe.rgb) * valid;
                }
            }
        }
    }

    float3 local = blend.local / max(0.125, blend.localWeight);
    float3 fallback = blend.fallback / max(0.001, blend.fallbackWeight);
    float coverage = saturate(blend.coverage);
    return lerp(fallback, local, coverage * coverage);
}

#if PS_PERM_GFORWARD && PS_REFLECTION_AS_DIFFUSE
ForwardOutput ShowReflection(MaterialVaryings input)
{
    float3 color;
    if (-input.viewPosition.z < cb_cluster.fClusterMaxFarReflections)
    {
        MaterialCluster cluster = FindMaterialCluster(input, -input.viewPosition.z);
        float3 view = normalize(-input.viewPosition);
        float3 reflected = reflect(-view, normalize(input.normal));
        color = SampleMaterialProbes(cluster, input.viewPosition, reflected, 1.0);
    }
    else
    {
        float4 diffuse = tDif.SampleBias(LinearWrapWrap_s, input.uv.xy, cb_fMipBias);
        color = lerp(input.color.rgb, diffuse.rgb, diffuse.a);
    }
    return WriteForward(color, 0.0, 1.0);
}
#endif
#endif
