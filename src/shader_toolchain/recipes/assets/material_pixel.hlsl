// Select the original pixel output layout. Each permutation exposes one commonPS.
#if PS_PERM_DEPTH
void commonPS(MaterialVaryings input)
{
    TestCoverage(input);
#if TRANSFER_CUTOFF
    DissolveDistance(input);
#endif
}
#elif PS_PERM_PICKING
float4 commonPS(MaterialVaryings input) : SV_Target0
{
    TestCoverage(input);
    return MaterialTint(input);
}
#elif PS_PERM_WIREFRAME
float4 commonPS(MaterialVaryings input) : SV_Target0
{
    return float4(1, 1, 1, 0.26);
}
#elif PS_PERM_OVERLAY
float4 commonPS(MaterialVaryings input) : SV_Target0
{
#if DISCARD_BEHIND_CENTER
    if (input.viewPosition.z < input.planeOrigin.z)
        discard;
#endif
#if PS_CONNECT_OVERLAY
    float2 screen = input.position.xy / float2(cb_vuViewportSize);
    float depth = tDepth.SampleLevel(LinearClampClamp, screen * cb_vPrevRenderScale, 0).r;
    if (input.position.z < depth)
        discard;
    float4 icon = taDif.SampleBias(LinearWrapWrap, input.uv, cb_fMipBias);
    return float4(lerp(input.color.rgb, icon.rgb, icon.a), 1.0);
#else
    float3 tool = tDif.SampleBias(LinearWrapWrap, input.uv, cb_fMipBias).rgb;
    return float4(tool, 1.0);
#endif
}
#elif PS_PERM_VISUALIZATION
float4 commonPS(MaterialVaryings input) : SV_Target0
{
    return VisualizeMaterial(input);
}
#elif PS_PERM_CHARACTER_ICON
// Albedo, view normals and the lit portrait are separate draws.
// The early returns belong in the entry point so FXC can emit real exits.
float4 commonPS(MaterialVaryings input) : SV_Target0
{
    float3 view = normalize(-input.viewPosition);
    MaterialSurface surface;
    ReadSurface(input, surface);
#if PS_MATERIAL_METAL && PS_METAL_REMAP_GLOSS_REFLECT
    ApplyPreviewMetal(surface.response);
#endif
#if PS_ALPHA_CUTOFF
    float alpha = surface.coverage;
#else
    float alpha = 1.0;
#endif
    if (vPass.x == 0)
        return float4(surface.albedo, alpha);
    else if (vPass.x == 1)
    {
#if PS_ASG_TEX || PS_AGS_TEX || SM_CAP_UV
        return float4(surface.normal, alpha);
#else
        // Only this pass needs a normal for portraits without probes or matcaps.
        return float4(MaterialNormal(input), alpha);
#endif
    }
    return float4(ShadePortrait(surface, view), alpha);
}
#elif PS_PERM_PREVIEW
float4 commonPS(MaterialVaryings input) : SV_Target0
{
    return PreviewMaterial(input);
}
#elif PS_PERM_GBUFFER
GBuffer commonPS(MaterialVaryings input)
{
    return WriteGBuffer(input);
}
#elif PS_PERM_IMPOSTOR
Impostor commonPS(MaterialVaryings input)
{
    return BakeImpostor(input);
}
#elif SM_REFLECTION_PASS
ReflectionSurface commonPS(MaterialVaryings input)
{
    return WriteReflectionSurface(input);
}
#elif SM_FORWARD_PASS
ForwardOutput commonPS(MaterialVaryings input)
{
#if SM_LASER_PASS
    return ShadeLaser(input);
#elif SM_TRANSPARENT && PS_WATER
    return ShadeWater(input);
#elif SM_GLASS_PASS || (PS_PERM_GFORWARD && PS_GLASS_OPAQUE)
    return ShadeGlass(input);
#elif PS_PERM_GFORWARD && PS_REFLECTION_AS_DIFFUSE && PS_REFLECTION_MULTI
    return ShowReflection(input);
#else
    return ShadeEffect(input);
#endif
}
#endif
