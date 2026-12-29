#if ((PS_PERM_FORWARD || PS_PERM_FORWARD_BEHIND) && !PS_LASER) || (PS_PERM_GFORWARD && PS_REFLECTION_AS_DIFFUSE && PS_REFLECTION_OFF)
#if PS_HOLOGRAM
ForwardOutput Hologram(MaterialVaryings input, float4 pattern)
{
    float depth = tDepth.Sample(LinearWrapWrap_s, input.screen.xy).r;
#if PS_PERM_FORWARD_BEHIND
    if (input.screen.z < depth)
        discard;
#endif
    float2 depths = cb_xViewToProjection._m23 / (float2(depth, input.screen.z) + cb_xViewToProjection._m22);
    float contact = 1.0 - saturate(6.0 * (depths.x - depths.y));
    float facing = dot(normalize(input.normal), normalize(-input.viewPosition));
    float intensity = abs(facing) * -0.4 + contact;

    float height = mul(viewToWorld, float4(input.viewPosition, 1)).z;
    float wave = sin(height * 0.6 + (cb_fTime + cb_fTime));
    float stripe = pattern.g - frac(cb_fTime * 0.25);
    float pulse = saturate(abs(abs(stripe) * 2.0 - 1.0) * 4.0 - 2.0);
    float scan = pulse * (pattern.a * max(0.25, wave));
    float flash = saturate(-5.0 * (pattern.r * max(0.0, wave)));
    intensity = saturate(intensity + scan * 0.5 + flash + saturate(pattern.b) + 0.6);
    float4 color = lerp(vMinColor, vMaxColor, intensity);
    return WriteForward(color.rgb, intensity * 0.125, color.a);
}
#elif LIGHT_CONE
ForwardOutput LightCone(MaterialVaryings input, float3 albedo)
{
    float depth = tDepth.Sample(PointClampClamp_s, input.screen.xy).r;
    float2 depths = cb_xViewToProjection._m23 / (float2(depth, input.screen.z) + cb_xViewToProjection._m22);
    float contact = 1.0 - saturate((depths.x - depths.y) * cb_lightCone.fInvDepthDist);
    float distance = length(input.viewPosition);
    float3 view = input.viewPosition / max(0.001, distance);
    float edge = 1.0 - abs(dot(normalize(input.normal), -view));
    float intensity = (1.0 - edge * edge) * (1.0 - contact * contact);
    float range = max(0.0, distance - cb_vNearFarViewCorner.x);
    float near = 1.0 - saturate((range - cb_lightCone.fNearFadeEnd) * cb_lightCone.fInvNearDist);
    float nearFade = 1.0 - near * near;
    float farFade = 1.0 - saturate(range * cb_lightCone.fInvFarDist);
    float3 color = albedo * (intensity * nearFade * (input.frontFace ? farFade : 1.0));
    float emission = cb_lightCone.fEmission * (color.r + color.g + color.b);
    float dark = 1.0 - (emission * farFade) * nearFade;
    float glow = 0.5 * max(0.0, 1.0 - dark * dark);
    return WriteForward(color, glow, MaterialTint(input).a);
}
#endif

ForwardOutput ShadeEffect(MaterialVaryings input)
{
#if PS_PERM_FORWARD_BEHIND && !PS_HOLOGRAM
    TestSceneDepth(input.screen);
#endif
    float4 diffuse = tDif.SampleBias(LinearWrapWrap_s, input.uv.xy, cb_fMipBias);
#if PS_HOLOGRAM
    return Hologram(input, diffuse);
#else
    float3 albedo = lerp(MaterialTint(input).rgb, diffuse.rgb, diffuse.a);
#if LIGHT_CONE
    return LightCone(input, albedo);
#else
    return WriteForward(albedo, 0.0, 1.0);
#endif
#endif
}
#endif
