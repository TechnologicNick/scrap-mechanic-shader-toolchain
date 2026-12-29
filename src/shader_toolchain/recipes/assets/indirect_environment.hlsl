#if PS_REFLECTION
ProbeLighting ReadSurfaceProbes(IndirectSurface surface, float2 material)
{
    ProbeLighting probes = (ProbeLighting)0;
    if (surface.depth < cb_cluster.fClusterMaxFarReflections)
    {
        float3 position = surface.position;
        float3 world = mul(viewToWorld, float4(position, 1.0)).xyz;
        float3 reflection = reflect(surface.view, surface.normal);
        float3 ray = normalize(mul((float3x3)viewToWorld, reflection));
        float3 normal = mul((float3x3)viewToWorld, surface.normal);
        float roughness = max((1.0 - material.x) * 0.25, 1.0 - material.y);
        probes = GatherClusterProbes(surface.cluster, world, ray, roughness, normal);
    }
    return probes;
}

float3 TintMetalReflection(float3 color, float3 diffuse, uint tag)
{
    if ((tag & 7u) == 6u)
    {
        uint index = (tag >> 3) & 31u;
        float4 metal = cb_profiles.arrMetal[index].vSpecularColor;
        float3 specular = lerp(diffuse, metal.rgb, metal.a);
        float darkness = abs(dot(1.0 - specular, 1.0 / 3.0));
        float boost = darkness * cb_profiles.arrMetal[index].fDiffuseCompensation + 1.0;
        color = color * specular * boost;
    }
    return color;
}

#if PS_PROBE_GI
float3 CombineProbeLight(IndirectSurface surface, float2 material, float3 diffuse, uint tag,
                         ProbeLighting probes)
{
    float roughness = 1.0 - material.y;
    float gloss = 1.0 - pow(abs(roughness), 0.75);
    float reflectivity = saturate((material.x * gloss) * 3.6);
    float shiny = min(1.0, max(0.0, reflectivity - 0.15) * (1.0 / 0.7));

    // Metallic and hair profiles use the original irradiance. Dark materials
    // also keep part of it, even when their albedo is close to black.
    uint profile = tag & 7u;
    float untinted = min(1.0, float(int(profile == 6u) + int(profile == 7u)));
    float darkness = 1.0 - max(0.3, dot(diffuse, float3(0.299, 0.587, 0.114)));
    untinted += (darkness * darkness) * (roughness * 0.15 + 0.125);
    untinted = saturate(shiny + untinted);
    float3 irradiance = probes.irradiance.rgb;
    float3 ambient = lerp(irradiance * diffuse, irradiance, untinted);

    float giWeight = 1.0 - shiny;
#if PS_CASCADE
    float facing = dot(cb_vDirectionalLightDirectionView, surface.normal);
    float ambientFloor = min(0.6, facing * 0.5 + 0.5);
    float dark = 1.0 - cb_fDirectionalLightIntensity;
    giWeight *= lerp(ambientFloor, 0.6, 1.0 - dark * dark);
#endif
    float matte = 1.0 - material.x;
    return probes.reflection * (1.0 - matte * matte) + giWeight * ambient;
}
#endif

float4 EvaluateEnvironment(IndirectSurface surface, float4 material, float3 diffuse, uint tag)
{
    float4 light = 0.0;
    if (material.w < 240.0 / 255.0)
    {
#if PS_PROBE_GI
        ProbeLighting probes = ReadSurfaceProbes(surface, material.xy);
        light.rgb = CombineProbeLight(surface, material.xy, diffuse, tag, probes);
        light.w = probes.irradiance.a;
#else
        float matte = 1.0 - material.x;
        float specular = 1.0 - matte * matte;
        if (specular > 0.1)
            light.rgb = ReadSurfaceProbes(surface, material.xy).reflection * specular;
#endif
    }
    light.rgb = TintMetalReflection(CompressIndirectHdr(light.rgb), diffuse, tag);
    return light;
}
#endif
