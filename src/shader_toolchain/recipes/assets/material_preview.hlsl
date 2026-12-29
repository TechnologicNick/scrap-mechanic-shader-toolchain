#if PS_PERM_PREVIEW
float3 PreviewLight()
{
    // Fixed studio light along the world-space direction (-1, -3, 3).
    const float3 direction = float3(-0.22941573, -0.688247204, 0.688247204);
    return normalize(mul((float3x3)worldToView, direction));
}

#if PS_GLASS_OPAQUE
float3 PreviewGlass(MaterialSurface surface, float3 view, float distance)
{
    float3 illumination = 0.0;
    float specular = 0.0;
    float transmitted = 0.0;
    if (cb_fDirectionalLightIntensity != 0.0)
    {
        float3 light = PreviewLight();
        float nDotL = dot(surface.normal, light);
        float transmission = max(0.0, nDotL) * cb_glass.fTransmissionRange;
        transmission = min(1.0, transmission + cb_glass.fTransmissionBase);
        illumination = DirectionalColor(nDotL, distance) * cb_fDirectionalLightIntensity;
        transmitted = cb_fDirectionalLightIntensity * transmission;
        float3 halfVector = normalize(light + view);
        float highlight = dot(halfVector, surface.normal) * 0.5 + 0.5;
        float exponent = surface.gloss * surface.gloss * 750.0 + 35.0;
        float scale = dot(surface.specular.xx, surface.gloss.xx);
        specular = saturate(pow(abs(highlight), exponent) * transmission * scale);
    }

    float response = saturate(transmitted) * cb_glass.fResponsiveGlowRange + cb_glass.fResponsiveGlowBase;
    illumination = lerp(illumination, 1.0, response * surface.glow);
    float grazing = 1.0 - dot(view, surface.normal);
    float reflectance = lerp(surface.gloss * 0.5 + 0.01, 1.0, pow(grazing, 5.0));
    float3 color = surface.albedo * illumination + illumination * (specular + reflectance);
    return surface.gloss * 0.12 + color;
}
#else
float3 PreviewSolid(MaterialSurface surface, float3 view)
{
    float3 light = PreviewLight();
    float nDotL = dot(surface.normal, light);
    float3 illumination = DirectionalColor(nDotL, 1.0);
    float3 highlight = 0.0;
#if PS_SHADER_QUALITY_LOW
    float visibility = min(1.0, nDotL * 0.5 + 0.5);
    highlight = illumination * SurfaceHighlight(surface, view, light, visibility);
#endif
    float3 reflection = 0.0;
#if PS_ASG_TEX
    float3 ray = mul((float3x3)viewToWorld, reflect(-view, surface.normal));
    float3 address = float3(ProbeUv(ray), 0);
    float lod = ProbeLod(surface.gloss);
    reflection = taReflection.SampleLevel(LinearMirrorMirror_s, address, lod).rgb * surface.specular;
#endif
    float3 lit = surface.albedo * illumination + highlight + reflection;
    float3 color = lerp(lit, surface.albedo, surface.glow);
    float luminance = dot(color, float3(0.299, 0.587, 0.114));
    return (color * 1.13) * (luminance * 0.2 + 1.4);
}
#endif

float4 commonPS(MaterialVaryings input) : SV_Target0
{
    float3 view = normalize(-input.viewPosition);
    MaterialSurface surface = ReadSurface(input);
#if PS_GLASS_OPAQUE
    float3 color = PreviewGlass(surface, view, length(input.viewPosition));
#else
    float3 color = PreviewSolid(surface, view);
#endif
#if PS_ALPHA_CUTOFF
    return float4(color, surface.coverage);
#else
    return float4(color, 1.0);
#endif
}
#endif
