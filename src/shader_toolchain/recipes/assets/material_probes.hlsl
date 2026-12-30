#if (SM_INDIRECT_CLUSTER && PS_REFLECTION) || (PS_REFLECTION_MULTI && (SM_CLUSTERED || (PS_PERM_GFORWARD && PS_REFLECTION_AS_DIFFUSE)))
struct ProbeBlend
{
    float3 local;
    float3 fallback;
    float fallbackWeight;
    float localWeight;
    float coverage;
#if PS_PROBE_GI
    float4 irradiance;
    float giWeight;
#endif
};

struct ProbeLighting
{
    float3 reflection;
#if PS_PROBE_GI
    float4 irradiance;
#endif
};

float ProbeBoxDistance(float3 position, float3 center, float3 extent)
{
    float3 delta = abs(center - position) - extent;
    float outside = length(max(0.0, delta));
    float inside = min(0.0, max(max(delta.x, delta.y), delta.z));
    return outside + inside;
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
    float depth = DecodeProbeDepth(encodedDepth);
    float3 hit = cb_reflections.vecProbes[id].vPosition + direction * depth;
    float3 delta = world - hit;
    float distanceSquared = dot(delta, delta);
    float distance = ProbeBoxDistance(hit, cb_reflections.vecProbes[id].vGpuPosition,
                                     cb_reflections.vecProbes[id].vGpuExtents);
    distance -= cb_reflections.vecProbes[id].fGpuMargin;
    float visibility = saturate(-distance * cb_reflections.vecProbes[id].fGpuMarginRcp);
    float alignment = dot(ray, direction) * 0.5 + 0.5;
    alignment *= alignment;
    float proximity = 1.0 - min(1.0, distanceSquared * (1.0 / 4096.0));
    float confidence = (proximity * proximity) * visibility;
    float boost = ((confidence * alignment) * fade) * 10.0 + 1.0;
    float weight = max(visibilityFloor, visibility) * fade;
    return boost * (weight * alignment);
}

#if PS_PROBE_GI
float4 ProbeIrradiance(uint id, float3 world, float3 normal, float slot)
{
    float3 uv = float3(ProbeUv(normal), slot);
    float4 gi = taGi.SampleLevel(LinearMirrorMirror, uv, 0.0);
#if SM_INDIRECT_AO
    float ao = taAo.SampleLevel(LinearMirrorMirror, uv, 0.0);
#else
    float ao = 0.0;
#endif
    float3 irradiance = gi.rgb + gi.rgb;
    float depth = DecodeProbeDepth(gi.w);
    float3 hit = cb_reflections.vecProbes[id].vPosition + normal * depth;
    float3 offset = world - hit;
    float distanceSquared = dot(offset, offset);
    float rangeSquared = bool(cb_reflections.vecProbes[id].fGiInfinit) ? 16384.0 : 9216.0;
    float fade = 1.0 - min(1.0, distanceSquared / rangeSquared);
    return float4(irradiance, ao) * fade;
}
#endif

ProbeLighting GatherClusterProbes(MaterialCluster cluster, float3 world, float3 ray,
                                  float roughness, float3 worldNormal)
{
    float lod = roughness * 5.0;
#if SM_INDIRECT_CLUSTER
    float visibilityFloor = 1.0 - saturate(roughness * 0.5);
#else
    float visibilityFloor = 1.0 - min(1.0, roughness * 0.5);
#endif
    float blur = lod - 3.0;
    float parallaxFade = 1.0 - saturate(blur + blur);

    float3 inverseRay = rcp(ray);
    ProbeBlend blend = (ProbeBlend)0;
    uint words = cluster.header & 0xff000000u;
    while (words)
    {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits) - 768;
            float distance = ProbeBoxDistance(world, cb_reflections.vecProbes[id].vPosition,
                                             cb_reflections.vecProbes[id].vExtents);
            distance -= cb_reflections.vecProbes[id].fMargin;
            distance *= cb_reflections.vecProbes[id].fGpuEnable;
            if (distance < 0.0)
            {
                float fade = saturate(-distance * cb_reflections.vecProbes[id].fMarginRcp);
                float fallback = cb_reflections.vecProbes[id].fIsFallback;
                float weight = (bool(fallback) ? 1.0 : fade) * cb_reflections.vecProbes[id].fBlend;
                float parallax = cb_reflections.vecProbes[id].fParallax;
                float slot = cb_reflections.vecProbes[id].fSlotIndex;
                if (fallback == 1.0)
                {
                    bool project = parallax == 1.0;
                    float3 exit = ProbeExitRay(id, world, ray, inverseRay);
                    float3 direction = project ? exit : ray;
                    float3 uv = float3(ProbeUv(direction), slot);
                    float3 color = taReflection.SampleLevel(LinearMirrorMirror, uv, lod).rgb;
                    blend.fallbackWeight += weight;
                    blend.fallback += color * weight;
                }
                else
                {
                    float amount = parallaxFade * parallax;
                    float3 exit = ProbeExitRay(id, world, ray, inverseRay);
                    float3 direction = normalize(lerp(ray, normalize(exit), amount));
                    float3 uv = float3(ProbeUv(direction), slot);
                    float4 probe = taReflection.SampleLevel(LinearMirrorMirror, uv, lod);
                    float score = LocalProbeScore(id, world, ray, direction, probe.a, fade, visibilityFloor);
                    // The weight sum uses a MAD. The color path multiplies in
                    // the opposite order and rounds before applying the mask.
                    float contribution = score * weight;
                    blend.localWeight += weight * score;
#if PS_PROBE_GI
                    float4 weighted = float4(probe.rgb * contribution, weight);
                    float4 local = weighted * float(score > 0.0);
                    blend.local += local.rgb;
                    blend.coverage += local.a;
#else
                    float valid = float(score > 0.0);
                    blend.coverage += weight * valid;
                    blend.local += probe.rgb * contribution * valid;
#endif
                }
#if PS_PROBE_GI
                if (bool(cb_reflections.vecProbes[id].fGiEnable))
                {
                    float4 irradiance = ProbeIrradiance(id, world, worldNormal, slot);
                    blend.giWeight += weight;
                    blend.irradiance += irradiance * weight;
                }
#endif
            }
        }
    }

    float3 local = blend.local / max(0.125, blend.localWeight);
    float3 fallback = blend.fallback / max(0.001, blend.fallbackWeight);
    float coverage = saturate(blend.coverage);
    ProbeLighting result;
    result.reflection = lerp(fallback, local, coverage * coverage);
#if PS_PROBE_GI
    result.irradiance = blend.irradiance / max(1.0, blend.giWeight);
#endif
    return result;
}

#if !SM_INDIRECT_CLUSTER
struct ProbeRay
{
    float3 direction;
    float roughness;
};

ProbeRay MaterialProbeRay(float3 reflected, float roughness)
{
    ProbeRay ray;
    ray.direction = mul((float3x3)viewToWorld, reflected);
    ray.roughness = pow(abs(roughness), 0.75);
    return ray;
}

float3 SampleMaterialProbes(MaterialCluster cluster, float3 position, float3 reflected, float gloss)
{
    float3 world = mul(viewToWorld, float4(position, 1)).xyz;
    ProbeRay ray = MaterialProbeRay(reflected, 1.0 - gloss);
    return GatherClusterProbes(cluster, world, ray.direction, ray.roughness, 0.0).reflection;
}
#endif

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
        float4 diffuse = tDif.SampleBias(LinearWrapWrap, input.uv.xy, cb_fMipBias);
        color = lerp(input.color.rgb, diffuse.rgb, diffuse.a);
    }
    return WriteForward(color, 0.0, 1.0);
}
#endif
#endif
