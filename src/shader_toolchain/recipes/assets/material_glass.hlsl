#if SM_GLASS_PASS || (PS_PERM_GFORWARD && PS_GLASS_OPAQUE)
#if PS_REFLECTION_SINGLE || PS_REFLECTION_OFF
float3 GlassReflection(MaterialSurface surface, float3 view, float roughness)
{
#if PS_REFLECTION_SINGLE || SM_SIMPLE_OPAQUE_GLASS
    float3 ray = mul((float3x3)viewToWorld, reflect(-view, surface.normal));
    float lod = ProbeLodFromRoughness(roughness);
    float3 address = float3(ProbeUv(ray), 0);
    float3 probe = taReflection.SampleLevel(LinearMirrorMirror, address, lod).rgb;
    return probe * surface.response.specular;
#else
    return 0.12;
#endif
}
#endif

#if SM_GLASS_PASS
#if PS_PERM_TRANSPARANT_SURFACE && PS_SHADER_QUALITY_HIGH
#if PS_REFRACTION
float GlassSceneDepth(float2 uv)
{
    float depth = tDepth.SampleLevel(PointClampClamp, uv, 0).r;
    bool projected = bool(1.0 - cb_xViewToProjection._m33);
    float perspective = cb_xViewToProjection._m23 / (depth + cb_xViewToProjection._m22);
    float orthographic = (1.0 - depth) * cb_vInverseCameraRange.y + cb_vNearFarViewCorner.x;
    return projected ? perspective : orthographic;
}
#endif

float4 GlassFrame(MaterialVaryings input, MaterialSurface surface, float3 view, float roughness)
{
    float2 uv = input.screen.xy;
#if PS_REFRACTION
    // Suppress distortion where the refracted point is in front of the glass.
    float2 ray = refract(view, surface.normal, cb_glass.fROI).xy;
    float scale = (cb_glass.fRefraction * cb_fProjectionScale) / -input.viewPosition.z;
    float2 offset = ray * scale * cb_vContainerPixelSize * cb_vRenderScale;
    float depth = GlassSceneDepth(uv + offset);
    float separation = depth + input.viewPosition.z;
    uv += offset * saturate(separation * depth);
#endif
#if PS_LEGACY_GLASS
    float blur = min(1.0, roughness * roughness);
    float lod = (cb_vRenderScale.x * blur) * 2.5;
#else
    float blur = saturate(roughness * roughness + cb_glass.fBlurriness);
#if PS_DEPTH_BLUR_DISTANCE
    float base = blur * 5.0;
    float amount = saturate(cb_glass.fDepthBlurRcp * separation);
    float adjusted = base * cb_glass.fDepthBlurBase + (base * amount) * cb_glass.fDepthBlurRange;
    float lod = (adjusted * saturate(100.0 * separation)) * cb_vRenderScale.x;
#else
    float lod = (cb_vRenderScale.x * blur) * 5.0;
#endif
#endif
    // Increase blur along the frame border and mirror the last texel of the mip.
    float2 edge = abs(uv - cb_vRenderScale * 0.5) / cb_vRenderScale;
    edge += edge;
    lod += 5.0 * saturate(5.0 * (max(edge.x, edge.y) - 0.8));
    float texels = exp2(lod);
    float2 clipped = min(cb_vRenderScale, uv);
    float2 limit = cb_vRenderScale - cb_vContainerPixelSize * texels;
    uv = clipped - max(0.0, uv - limit);
    return tFrame.SampleLevel(LinearMirrorMirror, uv, lod);
}
#endif

float GlassOpacity(bool front, float highlight, float fresnel)
{
    float opacity = front ? cb_glass.fTransparencyFront : cb_glass.fTransparencyBack;
    return saturate(opacity + highlight + fresnel);
}
#endif

#if PS_PERM_TRANSPARANT_BEHIND
ForwardOutput ShadeGlass(MaterialVaryings input)
{
    TestSceneDepth(input.screen);
    float3 view = normalize(-input.viewPosition);
    MaterialSurface surface;
    ReadSurface(input, surface);
    GlassView eye = PrepareGlassView(input.viewPosition, view);
    GlassResponse response = PrepareGlassResponse(surface.response);
    MaterialLighting sun = GlassSun(surface, eye, response, -cb_vDirectionalLightDirectionView, 1.0, 1.0);

    float3 ambient = 0.0;
#if PS_REFLECTION_SINGLE
    if (!bool(cb_fDirectionalLightIntensity))
    {
        float3 normal = mul((float3x3)viewToWorld, surface.normal);
        ambient = taReflection.SampleLevel(LinearMirrorMirror, float3(ProbeUv(normal), 0), 5).rgb;
    }
#endif
    float3 reflection = GlassReflection(surface, view, response.roughness);
    float3 illumination = lerp(sun.strongest + ambient, 1.0, surface.response.glow);
    float fresnel = GlassFresnel(surface, view);
    float alpha = GlassOpacity(input.frontFace, sun.highlight, fresnel);
    float specular = sun.highlight + fresnel;
    float3 color = surface.albedo * illumination + reflection * surface.response.gloss;
#if PS_TRANSPARENT_TINTED && !PS_LEGACY_GLASS_BLOCKS
    // Measure the tint before the specular highlights brighten the glass.
    float darkness = 1.0 - dot(color, float3(0.299, 0.587, 0.114));
    alpha *= darkness * 0.5 + 0.1;
#endif
    color += illumination * specular;
    return AccumulateBehind(color, alpha, input.screen.z, surface.albedo);
}
#else
ForwardOutput ShadeGlass(MaterialVaryings input)
{
    float3 view = normalize(-input.viewPosition);
    MaterialSurface surface;
    ReadSurface(input, surface);
    GlassView eye = PrepareGlassView(input.viewPosition, view);
    GlassResponse response = PrepareGlassResponse(surface.response);
    float distance = eye.distance;
    float occlusion = 1.0;
    float visibility = 1.0;
#if PS_GLASS_OPAQUE && SM_DETAILED_LIGHTING
    float2 temporal = tAo.Sample(PointClampClamp, input.screen.xy).rg * cb_glass.fAoMultiplier;
    occlusion = temporal.x;
#if PS_SHADER_QUALITY_HIGH
    visibility = temporal.y;
    if (bool(cb_fDirectionalLightIntensity))
    {
        if (cb_fTransparentUseCascade != 0.0)
        {
            visibility = saturate(visibility - CloudShadow(eye.worldPosition));
        }
    }
#endif
    surface.albedo *= occlusion;
#endif
    MaterialLighting lights = GlassSun(surface, eye, response, -cb_vDirectionalLightDirectionView,
                                       occlusion, visibility);
#if SM_CLUSTERED
    float3 probe = 0.0;
    float normalizedDepth = cb_vInverseCameraRange.x * eye.depth;
    if (InLightGrid(eye.depth))
        probe = AccumulateClusterLights(input, surface, view, eye.depth, normalizedDepth, lights);
#endif
#if PS_REFLECTION_MULTI && SM_CLUSTERED
    float3 reflection = probe * surface.response.specular;
#elif PS_REFLECTION_MULTI
    float3 reflection = 0.0;
#else
    float3 reflection = GlassReflection(surface, view, response.roughness);
#endif
    float3 direct = lights.strongest + lights.additive;
    float glow = surface.response.glow;
#if PS_RESPONSIVE_GLOW
    glow *= saturate(lights.transmitted) * cb_glass.fResponsiveGlowRange + cb_glass.fResponsiveGlowBase;
#endif
    float3 illumination = lerp(direct, 1.0, glow);
    glow = min(0.5, glow * 0.5);
    float fresnel = GlassFresnel(surface, view);
#if !PS_GLASS_OPAQUE
    float alpha = GlassOpacity(input.frontFace, lights.highlight, fresnel);
#endif
    float3 highlight = illumination * (lights.highlight + fresnel);
#if PS_SHADER_QUALITY_HIGH
    reflection += IndirectLight(input.screen.xy) * saturate(distance - 1.0);
#endif
    reflection *= surface.response.gloss;
#if PS_GLASS_OPAQUE
    float3 lit = surface.albedo * illumination + highlight + reflection;
    return WriteForward(ApplyGlowFog(lit, glow, distance, input.fog), glow, 1.0);
#else
#if PS_SHADER_QUALITY_HIGH
    float4 frame = GlassFrame(input, surface, view, response.roughness);
#else
    float4 frame = tFrame.SampleLevel(LinearMirrorMirror, FrameUv(input.screen.xy), 0);
#endif
#if PS_TRANSPARENT_TINTED
    float3 tinted = lerp(frame.rgb, surface.albedo * frame.rgb, alpha);
    float3 color = tinted + highlight + reflection;
#else
    float3 lit = surface.albedo * illumination + highlight + reflection;
    float3 color = lerp(frame.rgb, lit, alpha);
#endif
    color = ApplyGlowFog(color, glow, distance, input.fog);
    // Both targets carry the stronger alpha. Operand order matters for
    // opposite signed zeros, so check the compiled max in the glass probe.
    return WriteForward(color, glow * 0.5, max(alpha, frame.a));
#endif
}
#endif
#endif
