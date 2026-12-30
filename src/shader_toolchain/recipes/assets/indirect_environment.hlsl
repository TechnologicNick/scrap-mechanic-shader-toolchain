#if PS_REFLECTION
ProbeLighting ReadSurfaceProbes(IndirectSurface surface, IndirectMaterial material)
{
    float roughness = max(material.roughness, material.matte * 0.25);
    float3 ray = normalize(mul((float3x3)viewToWorld, surface.reflected));
    return GatherClusterProbes(surface.cluster, surface.world, ray, roughness, surface.worldNormal);
}

float3 TintMetalReflection(float3 color, float3 diffuse, uint tag, bool isMetal)
{
    if (isMetal)
    {
        uint index = MaterialProfileIndex(tag);
        float4 metal = cb_profiles.arrMetal[index].vSpecularColor;
        float3 specular = lerp(diffuse, metal.rgb, metal.a);
        float darkness = abs(dot(1.0 - specular, 1.0 / 3.0));
        color *= specular;
        color *= darkness * cb_profiles.arrMetal[index].fDiffuseCompensation + 1.0;
    }
    return color;
}

#if PS_PROBE_GI
// Metals and terrain keep the original irradiance. Dark materials retain
// part of it even when their albedo is close to black.
float UntintedWeight(IndirectMaterial material, float shiny)
{
    float3 diffuse = material.diffuse.rgb;
#if SM_SCREEN_GI
    int special = (int(material.metal) + int(!material.lit)) + int(material.terrain);
#else
    int special = int(material.metal) + int(material.terrain);
#endif
    float untinted = min(1.0, float(special));
    float scale = material.roughness * 0.15 + 0.125;
    float darkness = 1.0 - max(0.3, dot(diffuse, float3(0.299, 0.587, 0.114)));
    untinted += (darkness * darkness) * scale;
    return saturate(untinted + shiny);
}

float IrradianceWeight(IndirectSurface surface, float shiny)
{
    float giWeight = 1.0 - shiny;
#if PS_CASCADE
    float dark = 1.0 - cb_fDirectionalLightIntensity;
    float intensity = 1.0 - dark * dark;
    float facing = dot(cb_vDirectionalLightDirectionView, surface.normal);
    float ambientFloor = min(0.6, facing * 0.5 + 0.5);
    giWeight *= lerp(ambientFloor, 0.6, intensity);
#endif
    return giWeight;
}
#endif

// RGB is incident light. Alpha carries the blended probe occlusion.
float4 EvaluateEnvironment(IndirectSurface surface, IndirectMaterial material,
#if SM_SCREEN_GI
                           ScreenGi gi,
#endif
                           inout float2 ao, inout float hitCache)
{
    float4 light = 0.0;
    float3 diffuse = material.diffuse.rgb;
#if PS_PROBE_GI
#if SM_SCREEN_GI
    float shiny = gi.response.gloss;
    float3 screenBounce;
    float probeWeight;
    ResolveScreenGi(surface, gi, ao, hitCache, screenBounce, probeWeight);
#else
    float shiny = IndirectShininess(material.specular, material.roughness);
#endif
    float untinted = UntintedWeight(material, shiny);
#if SM_SCREEN_GI
    float3 screenGi = lerp(screenBounce * diffuse, screenBounce, untinted);
#if SM_INDIRECT_AO
    float bounceWeight = min(1.0, ao.y + shiny);
#endif
#endif
    if (material.lit)
    {
        float specular = 1.0 - material.matte * material.matte;
        float irradianceWeight = IrradianceWeight(surface, shiny);
        ProbeLighting probes = (ProbeLighting)0;
        if (surface.depth < cb_cluster.fClusterMaxFarReflections)
            probes = ReadSurfaceProbes(surface, material);
        float3 reflection = probes.reflection * specular;
        float3 irradiance = probes.irradiance.rgb;
        float3 ambient = lerp(irradiance * diffuse, irradiance, untinted);
        ambient *= irradianceWeight;
#if SM_SCREEN_GI
        ambient *= probeWeight;
        reflection *= probeWeight;
#endif
        light.rgb = reflection + ambient;
        light.w = probes.irradiance.a;
    }
#if SM_SCREEN_GI
#if SM_INDIRECT_AO
    screenGi *= bounceWeight;
#endif
    light.rgb += screenGi;
#endif
#else
    if (material.lit)
    {
        float specular = 1.0 - material.matte * material.matte;
        if (specular > 0.1)
        {
            float3 reflection = 0.0;
            if (surface.depth < cb_cluster.fClusterMaxFarReflections)
                reflection = ReadSurfaceProbes(surface, material).reflection;
            light.rgb = reflection * specular;
        }
    }
#endif
    light.rgb = TintMetalReflection(CompressIndirectHdr(light.rgb), diffuse, material.tag, material.metal);
    return light;
}
#endif
