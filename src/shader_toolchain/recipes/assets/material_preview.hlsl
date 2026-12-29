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
    GlassLighting sun = GlassSun(surface, input.viewPosition, view, PreviewLight(), distance, 1.0, 1.0);
    float response = saturate(sun.transmitted) * cb_glass.fResponsiveGlowRange + cb_glass.fResponsiveGlowBase;
    float3 illumination = lerp(sun.illumination, 1.0, response * surface.glow);
    float highlight = sun.highlight + GlassFresnel(surface, view);
    float3 color = surface.albedo * illumination + illumination * highlight;
    return surface.gloss * 0.12 + color;
}
#else
float3 PreviewSolid(MaterialSurface surface, float3 view)
{
    float3 light = PreviewLight();
    float nDotL = dot(surface.normal, light);
    float3 illumination = DirectionalColor(nDotL, 1.0, 1.0, 1.0);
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
