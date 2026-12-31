#if ((PS_PERM_FORWARD || PS_PERM_FORWARD_BEHIND) && !PS_LASER) || (PS_PERM_GFORWARD && !PS_GLASS_OPAQUE && PS_REFLECTION_OFF)
#if PS_EDITOR_VISUALIZATION
// Each cell has a fine border. A second grid repeats every 16 world units.
float3 GridLines(float3 position, float start, float end)
{
    float3 cell = frac(position) - 0.5;
    return smoothstep(start, end, abs(cell + cell));
}

ForwardOutput EditorGrid(MaterialVaryings input)
{
    float3 normal = normalize(input.normal);
    float3 world = mul(viewToWorld, float4(input.viewPosition, 1)).xyz;
    float3 direction = mul((float3x3)viewToWorld, normal);
    // Fade the grid on axes parallel to the normal.
    float3 axes = abs(direction) * abs(direction);
    axes *= axes;
    float3 weight = max(0.0, 1.0 - axes * axes);
    float facing = input.frontFace ? normal.z : 1.0;
    float background = facing * facing;
    float3 coarse = GridLines(world * (1.0 / 16.0), 0.99, 0.994);
    float3 fine = GridLines(world, 0.95, 0.98);
    float3 grid = min(1.0, coarse * weight + (fine * weight) * 0.6);
    float strength = max(max(max(grid.x, grid.y), grid.z), 0.2 * background);
    float3 color = input.color.rgb * strength;
    float alpha = input.color.a * (input.frontFace ? 1.0 : 0.5);
    return WriteForward(color, 0.0, alpha);
}
#elif PS_LIGHT_MAP
ForwardOutput BakedLight(MaterialVaryings input, float3 albedo)
{
    float3 normal = normalize(input.normal);
    float3 view = normalize(-input.viewPosition);
    float rim = 1.0 - abs(dot(view, normal));
    float specular = 0.175 * min(1.0, 0.5 * (rim * rim));
    float3 ray = mul((float3x3)viewToWorld, reflect(view, normal));
    float3 reflection = taReflection.SampleLevel(LinearMirrorMirror, float3(ProbeUv(ray), 5), 0).rgb;
    float3 diffuse = albedo * tLightMap.Sample(LinearClampClamp, input.detailUv).r;
    float3 color = reflection * specular + (diffuse + diffuse);
    float height = mul(viewToWorld, float4(input.viewPosition, 1)).z;
    float4 fog = MaterialFog(height, length(input.viewPosition));
    return WriteForward(lerp(color, fog.rgb, fog.a), 0.0, 1.0);
}
#elif PS_HOLOGRAM
ForwardOutput Hologram(MaterialVaryings input)
{
    float depth = tDepth.Sample(LinearWrapWrap, input.screen.xy).r;
#if PS_PERM_FORWARD_BEHIND
    if (input.screen.z < depth)
        discard;
#endif
    float2 depths = cb_xViewToProjection._m23 / (float2(depth, input.screen.z) + cb_xViewToProjection._m22);
    float contact = 1.0 - saturate(6.0 * (depths.x - depths.y));
    float3 view = normalize(-input.viewPosition);
    float facing = dot(normalize(input.normal), view);
    float intensity = abs(facing) * -0.4 + contact;

    float height = mul(viewToWorld, float4(input.viewPosition, 1)).z;
    float wave = sin(height * 0.6 + (cb_fTime + cb_fTime));
    // Red and alpha modulate the wave. Green offsets the scan and blue adds a base glow.
    float4 pattern = tDif.SampleBias(LinearWrapWrap, input.uv.xy, cb_fMipBias);
    float stripe = pattern.g - frac(cb_fTime * 0.25);
    float pulse = saturate(abs(abs(stripe) * 2.0 - 1.0) * 4.0 - 2.0);
    float scan = pulse * (max(0.25, wave) * pattern.a);
    float flash = saturate(-5.0 * (max(0.0, wave) * pattern.r));
    float baseGlow = saturate(pattern.b);
    intensity = saturate(intensity + scan * 0.5 + flash + baseGlow + 0.6);
    float4 color = lerp(vMinColor, vMaxColor, intensity);
    return WriteForward(color.rgb, intensity * 0.125, color.a);
}
#elif LIGHT_CONE
ForwardOutput LightCone(MaterialVaryings input, float3 albedo)
{
    float3 normal = normalize(input.normal);
    float depth = tDepth.Sample(PointClampClamp, input.screen.xy).r;
    float2 depths = cb_xViewToProjection._m23 / (float2(depth, input.screen.z) + cb_xViewToProjection._m22);
    float distance = length(input.viewPosition);
    float3 view = input.viewPosition / max(0.001, distance);
    float range = max(0.0, distance - cb_vNearFarViewCorner.x);
    float edge = 1.0 - abs(dot(normal, -view));
    float edgeFactor = 1.0 - edge * edge;
    float contact = 1.0 - saturate((depths.x - depths.y) * cb_lightCone.fInvDepthDist);
    float contactFactor = 1.0 - contact * contact;
    float near = 1.0 - saturate((range - cb_lightCone.fNearFadeEnd) * cb_lightCone.fInvNearDist);
    float nearFade = 1.0 - near * near;
    float farFade = 1.0 - saturate(range * cb_lightCone.fInvFarDist);
    // The back face keeps its color at the far end. Both faces fade their glow.
    float intensity = edgeFactor * contactFactor;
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
#if PS_EDITOR_VISUALIZATION
    return EditorGrid(input);
#elif PS_HOLOGRAM
    return Hologram(input);
#else
    float4 diffuse = tDif.SampleBias(LinearWrapWrap, input.uv.xy, cb_fMipBias);
    float3 albedo = lerp(MaterialTint(input).rgb, diffuse.rgb, diffuse.a);
#if LIGHT_CONE
    return LightCone(input, albedo);
#elif PS_LIGHT_MAP
    return BakedLight(input, albedo);
#elif PS_ALPHA_CUTOFF
    if (diffuse.a < 0.5)
        discard;
    return WriteForward(albedo, 0.0, diffuse.a);
#elif PS_ASG_TEX
    float glow = tAsg.SampleBias(LinearWrapWrap, input.uv.xy, cb_fMipBias).b;
    return WriteForward(albedo, glow * input.color.a, 1.0);
#else
    return WriteForward(albedo, 0.0, 1.0);
#endif
#endif
}
#endif
