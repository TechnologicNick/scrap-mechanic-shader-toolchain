#if SM_GLASS_PASS || (PS_PERM_GFORWARD && PS_GLASS_OPAQUE)
#if PS_REFLECTION_SINGLE || PS_REFLECTION_OFF
float3 GlassReflection(MaterialSurface surface, float3 view)
{
#if PS_REFLECTION_SINGLE || SM_SIMPLE_OPAQUE_GLASS
    float3 ray = mul((float3x3)viewToWorld, reflect(-view, surface.normal));
    float3 address = float3(ProbeUv(ray), 0);
    float3 probe = taReflection.SampleLevel(LinearMirrorMirror_s, address, ProbeLod(surface.gloss)).rgb;
    return probe * surface.specular;
#else
    return 0.12;
#endif
}
#endif

#if !PS_PERM_TRANSPARANT_BEHIND
float3 GlassFog(float3 color, float glow, float distance, float4 fog)
{
    float strength = glow * 0.35;
    float fade = 1.0 - min(1.0, 0.01 * distance);
    strength *= fade;
    float brightest = max(max(abs(color.r), abs(color.g)), abs(color.b));
    return lerp(color, fog.rgb, fog.a * (1.0 - strength * brightest));
}
#endif

#if SM_GLASS_PASS
float GlassOpacity(bool front, float highlight, float fresnel)
{
    float opacity = front ? cb_glass.fTransparencyFront : cb_glass.fTransparencyBack;
    return saturate(opacity + highlight + fresnel);
}
#endif

#if PS_PERM_TRANSPARANT_BEHIND
ForwardOutput commonPS(MaterialVaryings input)
{
    TestSceneDepth(input.screen);
    float3 view = normalize(-input.viewPosition);
    MaterialSurface surface = ReadSurface(input);
    GlassLighting sun = GlassSun(surface, view, -cb_vDirectionalLightDirectionView, length(input.viewPosition), 1.0);

    float3 ambient = 0.0;
#if PS_REFLECTION_SINGLE
    if (cb_fDirectionalLightIntensity == 0.0)
    {
        float3 normal = mul((float3x3)viewToWorld, surface.normal);
        ambient = taReflection.SampleLevel(LinearMirrorMirror_s, float3(ProbeUv(normal), 0), 5).rgb;
    }
#endif
    float3 reflection = GlassReflection(surface, view);
    float3 illumination = lerp(sun.illumination + ambient, 1.0, surface.glow);
    float fresnel = GlassFresnel(surface, view);
    float alpha = GlassOpacity(input.frontFace, sun.highlight, fresnel);
    float3 color = surface.albedo * illumination + reflection * surface.gloss;
#if PS_TRANSPARENT_TINTED && !PS_LEGACY_GLASS_BLOCKS
    float darkness = 1.0 - dot(color, float3(0.299, 0.587, 0.114));
    alpha *= darkness * 0.5 + 0.1;
#endif
    color += illumination * (sun.highlight + fresnel);
    return AccumulateBehind(color, alpha, input.screen.z, surface.albedo);
}
#else
ForwardOutput commonPS(MaterialVaryings input)
{
    float3 view = normalize(-input.viewPosition);
    MaterialSurface surface = ReadSurface(input);
    float distance = length(input.viewPosition);
    float occlusion = 1.0;
#if PS_GLASS_OPAQUE && SM_DETAILED_LIGHTING
    occlusion = tAo.Sample(PointClampClamp_s, input.screen.xy).r * cb_glass.fAoMultiplier;
    surface.albedo *= occlusion;
#endif
    GlassLighting sun = GlassSun(surface, view, -cb_vDirectionalLightDirectionView, distance, occlusion);
#if SM_CLUSTERED
    LocalLighting lights = (LocalLighting)0;
    lights.strongest = sun.illumination;
    lights.additive = 0.0;
    lights.transmitted = sun.transmitted;
    lights.highlight = sun.highlight;
    lights = ClusterLights(input, surface, view, lights);
    sun.illumination = lights.strongest + lights.additive;
    sun.highlight = lights.highlight;
    sun.transmitted = lights.transmitted;
#endif
    float glow = surface.glow;
#if PS_RESPONSIVE_GLOW
    glow *= saturate(sun.transmitted) * cb_glass.fResponsiveGlowRange + cb_glass.fResponsiveGlowBase;
#endif
    float3 illumination = lerp(sun.illumination, 1.0, glow);
    glow = min(0.5, glow * 0.5);
    float fresnel = GlassFresnel(surface, view);
    float3 highlight = illumination * (sun.highlight + fresnel);
#if PS_REFLECTION_MULTI && SM_CLUSTERED
    float3 reflection = (lights.reflection * surface.specular) * surface.gloss;
#elif PS_REFLECTION_MULTI
    float3 reflection = 0.0;
#else
    float3 reflection = GlassReflection(surface, view) * surface.gloss;
#endif
#if PS_GLASS_OPAQUE
    float3 lit = surface.albedo * illumination + highlight + reflection;
    return WriteForward(GlassFog(lit, glow, distance, input.fog), glow, 1.0);
#else
    float alpha = GlassOpacity(input.frontFace, sun.highlight, fresnel);
    float4 frame = tFrame.SampleLevel(LinearMirrorMirror_s, FrameUv(input.screen.xy), 0);
#if PS_TRANSPARENT_TINTED
    float3 tinted = lerp(frame.rgb, surface.albedo * frame.rgb, alpha);
    float3 color = tinted + highlight + reflection;
#else
    float3 lit = surface.albedo * illumination + highlight + reflection;
    float3 color = lerp(frame.rgb, lit, alpha);
#endif
    color = GlassFog(color, glow, distance, input.fog);
    return WriteForward(color, glow * 0.5, max(frame.a, alpha));
#endif
}
#endif
#endif
