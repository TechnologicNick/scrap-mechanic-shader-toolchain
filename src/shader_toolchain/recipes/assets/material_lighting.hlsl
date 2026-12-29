#if PS_PERM_PREVIEW
float3 DirectionalColor(float nDotL, float distance)
{
    float angle = nDotL * 0.5 + 0.5;
    float2 uv = float2(cb_fTimeOfDay, saturate(angle));
    float3 sunlight = tLightColorMap.SampleLevel(LinearWrapClamp_s, uv, 0).rgb;
    float3 gradient = lerp(cb_vDirectionalShadowColor.rgb, sunlight, angle);

    float nearFactor = 1.0 - min(1.0, distance * 0.004);
    float threshold = lerp(0.4, 0.6, nearFactor * nearFactor);
    float range = 1.0 - threshold;
    float direct = saturate(angle - threshold) / range;
    float brightness = direct * direct * (range + 0.2) + threshold;
    return gradient * (cb_fDirectionalLightMapMul * brightness);
}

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

#if PS_ASG_TEX && !PS_GLASS_OPAQUE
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
#endif
