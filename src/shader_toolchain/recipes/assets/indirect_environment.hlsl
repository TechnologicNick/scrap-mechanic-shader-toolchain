#if PS_REFLECTION
ProbeLighting ReadSurfaceProbes(IndirectSurface surface, float2 material)
{
    ProbeLighting probes = (ProbeLighting)0;
    if (surface.depth < cb_cluster.fClusterMaxFarReflections)
    {
        float3 position = surface.position;
        float3 world = mul(viewToWorld, float4(position, 1.0)).xyz;
#if SM_SCREEN_GI
        float3 reflection = surface.reflected;
#else
        float3 reflection = reflect(surface.view, surface.normal);
#endif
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
float ProbeShininess(float2 material)
{
    float roughness = 1.0 - material.y;
    float gloss = 1.0 - pow(abs(roughness), 0.75);
    float reflectivity = saturate((material.x * gloss) * 3.6);
    return min(1.0, max(0.0, reflectivity - 0.15) * (1.0 / 0.7));
}

// Metallic and hair profiles use the original irradiance. Dark materials
// also keep part of it, even when their albedo is close to black.
float UntintedWeight(float4 material, float3 diffuse, uint tag, float shiny)
{
    uint profile = tag & 7u;
#if SM_SCREEN_GI
    int special = (int(material.w >= 240.0 / 255.0) + int(profile == 6u)) + int(profile == 7u);
#else
    int special = int(profile == 6u) + int(profile == 7u);
#endif
    float untinted = min(1.0, float(special));
    float darkness = 1.0 - max(0.3, dot(diffuse, float3(0.299, 0.587, 0.114)));
    untinted += (darkness * darkness) * ((1.0 - material.y) * 0.15 + 0.125);
    return saturate(shiny + untinted);
}

float IrradianceWeight(IndirectSurface surface, float shiny)
{
    float giWeight = 1.0 - shiny;
#if PS_CASCADE
    float facing = dot(cb_vDirectionalLightDirectionView, surface.normal);
    float ambientFloor = min(0.6, facing * 0.5 + 0.5);
    float dark = 1.0 - cb_fDirectionalLightIntensity;
    giWeight *= lerp(ambientFloor, 0.6, 1.0 - dark * dark);
#endif
    return giWeight;
}
#endif

float4 EvaluateEnvironment(IndirectSurface surface, float4 material, float3 diffuse, uint tag,
#if SM_SCREEN_GI
                           GiHistory history, bool deferred,
#endif
                           inout float ao, inout float hitCache)
{
    float4 light = 0.0;
    float matte = 1.0 - material.x;
    float specular = 1.0 - matte * matte;
#if PS_PROBE_GI
    float shiny = ProbeShininess(material.xy);
    float untinted = UntintedWeight(material, diffuse, tag, shiny);
#if SM_SCREEN_GI
    ScreenBounce bounce = ResolveScreenGi(surface, material.w, shiny, ao, history);
    hitCache = bounce.hitCache;
    ao = bounce.ao;
    float3 screenGi = lerp(bounce.color * diffuse, bounce.color, untinted);
    if (deferred)
        light = 0.0;
    else
#else
    if (material.w < 240.0 / 255.0)
#endif
    {
        ProbeLighting probes = ReadSurfaceProbes(surface, material.xy);
        float3 irradiance = probes.irradiance.rgb;
        float3 ambient = lerp(irradiance * diffuse, irradiance, untinted);
        ambient *= IrradianceWeight(surface, shiny);
        float3 reflection = probes.reflection * specular;
#if SM_SCREEN_GI
        ambient *= bounce.probeWeight;
        reflection *= bounce.probeWeight;
#endif
        light.rgb = reflection + ambient;
        light.w = probes.irradiance.a;
    }
#if SM_SCREEN_GI
#if SM_INDIRECT_AO
    screenGi *= min(1.0, shiny + ao);
#endif
    light.rgb += screenGi;
#endif
#else
    if (material.w < 240.0 / 255.0)
    {
        if (specular > 0.1)
            light.rgb = ReadSurfaceProbes(surface, material.xy).reflection * specular;
    }
#endif
    light.rgb = TintMetalReflection(CompressIndirectHdr(light.rgb), diffuse, tag);
    return light;
}
#endif
