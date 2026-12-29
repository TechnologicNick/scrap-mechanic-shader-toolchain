#if PS_PERM_PREVIEW || (SM_SURFACE && !PS_PERM_CHARACTER_ICON && (PS_GLASS || PS_GLASS_OPAQUE))
float3 DirectionalColor(float nDotL, float distance, float occlusion, float visibility)
{
    float angle = nDotL * 0.5 + 0.5;
    float2 uv = float2(cb_fTimeOfDay, saturate(angle));
    float3 sunlight = tLightColorMap.SampleLevel(LinearWrapClamp_s, uv, 0).rgb;
    float3 gradient = lerp(cb_vDirectionalShadowColor.rgb, sunlight, angle * visibility);

    float far = min(1.0, distance * 0.004);
    float nearFactor = 1.0 - far;
    float ao = lerp(occlusion, 1.0, far);
    float ao2 = ao * ao;
    float threshold = lerp(0.4 * (ao2 * ao2), lerp(0.4, 0.6, ao2), nearFactor * nearFactor);
    float range = 1.0 - threshold;
    float direct = saturate(angle - threshold) / range;
    float brightness = direct * direct * (range + 0.2) + threshold;
    return gradient * (cb_fDirectionalLightMapMul * brightness);
}

#if PS_GLASS || PS_GLASS_OPAQUE
struct GlassLighting
{
    float3 illumination;
    float highlight;
    float transmitted;
};

GlassLighting GlassSun(MaterialSurface surface, float3 position, float3 view, float3 light,
                       float distance, float occlusion, float visibility)
{
    GlassLighting sun = (GlassLighting)0;
#if SM_SIMPLE_OPAQUE_GLASS
    sun.illumination = 0.4;
#endif
    if (cb_fDirectionalLightIntensity != 0.0)
    {
        float nDotL = dot(surface.normal, light);
#if SM_GLASS_PASS && PS_SHADER_QUALITY_HIGH
        visibility = TransparentVisibility(mul(viewToWorld, float4(position, 1)).xyz, position.z, nDotL);
#endif
#if PS_TRANSMISSION
        float transmission = max(0.0, nDotL) * cb_glass.fTransmissionRange;
        transmission = min(visibility, transmission + cb_glass.fTransmissionBase);
#else
        float transmission = min(visibility, abs(nDotL));
#endif
        sun.illumination = DirectionalColor(nDotL, distance, occlusion, visibility) * cb_fDirectionalLightIntensity;
        sun.transmitted = (cb_fDirectionalLightIntensity * visibility) * transmission;
        float3 halfVector = normalize(light + view);
        float highlight = dot(halfVector, surface.normal) * 0.5 + 0.5;
        float exponent = surface.gloss * surface.gloss * 750.0 + 35.0;
        float scale = dot(surface.specular.xx, surface.gloss.xx);
        sun.highlight = saturate(pow(abs(highlight), exponent) * transmission * scale);
    }
    return sun;
}

float GlassFresnel(MaterialSurface surface, float3 view)
{
    float grazing = 1.0 - dot(view, surface.normal);
#if PS_LEGACY_GLASS
    float base = surface.gloss * 0.12 + 0.01;
#else
    float base = surface.gloss * 0.5 + 0.01;
#endif
    return lerp(base, 1.0, pow(grazing, 5.0));
}

#endif

#if PS_SHADER_QUALITY_LOW && !PS_GLASS_OPAQUE
float SurfaceHighlight(MaterialSurface surface, float3 view, float3 light, float visibility)
{
    float3 halfVector = normalize(light + view);
    float alignment = abs(dot(halfVector, surface.normal) * 0.5 + 0.5);
    float gloss2 = surface.gloss * surface.gloss;
    float bias = (1.0 - surface.specular) + gloss2 * -0.5;
    float peak = pow(alignment, gloss2 * 750.0 + 35.0);
    float scale = dot(surface.specular.xx, surface.gloss.xx);

    float grazing = 1.0 - abs(dot(view, surface.normal));
#if PS_MATERIAL_METAL || PS_MATERIAL_HAIR
    float rim = pow(max(0.01, grazing * (0.5 + surface.gloss)), gloss2 * 2.4 + 1.8);
#else
    float exponent = gloss2 * (surface.specular * 1.2 + 0.5) + 1.8;
    float rim = pow(max(0.01, grazing * (1.0 + surface.gloss)), max(0.01, exponent));
#endif
    float falloff = (alignment * alignment - bias) * (1.0 + bias);
    return max(saturate(rim * falloff * visibility), peak * visibility * scale);
}
#endif

#endif

#if (PS_PERM_PREVIEW && PS_ASG_TEX && !PS_GLASS_OPAQUE) || (PS_PERM_CHARACTER_ICON && (PS_ASG_TEX || PS_AGS_TEX)) || PS_REFLECTION_SINGLE || PS_REFLECTION_MULTI || SM_SIMPLE_OPAQUE_GLASS || PS_LIGHT_MAP
float2 ProbeUv(float3 direction)
{
    float l1 = abs(direction.x) + abs(direction.y) + abs(direction.z);
    float2 uv = direction.xy * rcp(max(0.0001, l1));
    float2 folded = 1.0 - abs(uv.yx);
    folded = uv < 0.0 ? -folded : folded;
    uv = direction.z <= 0.0 ? folded : uv;

    // Reflection probes use the mirrored tile two cells from the origin.
    uv += float2(-2, 2);
    uv = max(abs(uv.x), abs(uv.y)) >= 1.0 ? -uv : uv;
    return uv * 0.5 + 0.5;
}

float ProbeLod(float gloss)
{
    float roughness = max(0.01, 1.0 - gloss);
    return 5.0 * (1.0 / rsqrt(roughness));
}
#endif
