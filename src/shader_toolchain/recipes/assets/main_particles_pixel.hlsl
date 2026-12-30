struct ParticleOutput
{
    float4 color : SV_Target0;
#if FORWARD
    float4 glow : SV_Target1;
#endif
};

#if CUTOFF
// A zero byte disables the fade. The other 255 codes span widths 0 to 1.
float CutoffFade(float alpha, float cutoff, float length, float fadeByte, float normalizedFade)
{
    bool enabled = fadeByte >= 1.0;
    float width = max(0.00001, (normalizedFade - 1.0 / 255.0) * (255.0 / 254.0));
    float edge = saturate(abs(alpha - cutoff) - length * (0.5 / 255.0));
    return enabled ? max(0.0, 1.0 - edge / width) : 1.0;
}
#endif

#if NORMALS
// Atlas RG stores a normal in the billboard frame. Blue carries intensity.
float ParticleLighting(ParticleVaryings input, float2 encoded, float strength)
{
    float2 xy = encoded * (508.0 / 255.0) - 1.0;
    float3 normal;
    normal.z = sqrt(max(0.0, 1.0 - dot(xy, xy)));
    normal.x = dot(input.tangent.yx * float2(1, -1), xy);
    normal.y = dot(input.tangent, xy);
    normal = normalize(normal);
    float facing = dot(normalize(input.lightDirection), normal) * 0.5 + 0.5;
    float base = 1.0 - strength;
    return mad(facing, strength, base);
}
#endif

// The additive variant stores brightness separately because its alpha is zero.
// The mixed mode interpolates both color and glow between the two encodings.
float4 BlendParticle(float4 color, float fade, uint flags, out float brightness)
{
    float alpha = color.a * fade;
    float4 premultiplied = float4(color.rgb * alpha, alpha);
#if PS_ADDITIVE_BLEND || PS_BLEND_ADD
    bool useAlpha = (flags & 0x00100000u) != 0;
#if PS_BLEND_ADD && PS_ADDITIVE_BLEND
    bool mixed = (flags & 0x00200000u) != 0;
#endif
    float4 additive = float4(color.rgb * fade, 0.0);
    brightness = (additive.r + additive.g + additive.b) * (1.0 / 3.0);
#if PS_BLEND_ADD
#if PS_ADDITIVE_BLEND
    if (mixed)
#endif
    {
        additive = lerp(additive, premultiplied, color.a);
        brightness = lerp(brightness, alpha, additive.a);
    }
#endif
#if FORWARD
    float3 rgb = useAlpha ? premultiplied.rgb : additive.rgb;
    float2 alphaAndGlow = useAlpha ? alpha.xx : float2(additive.a, brightness);
    brightness = alphaAndGlow.y;
    return float4(rgb, alphaAndGlow.x);
#else
    return useAlpha ? premultiplied : additive;
#endif
#else
    brightness = alpha;
    return premultiplied;
#endif
}

ParticleOutput mainPS(ParticleVaryings input)
{
    uint id = input.techniqueId;
    uint flags = arrTechniquesPS[id].uData;
    uint packed = arrTechniquesPS[id].uCutoffLengthFade_NormalRange_GlowStrength;
#if CUTOFF
    float cutoffLength = float(packed >> 24);
    float fadeByte = float((packed >> 16) & 255);
    float normalizedFade = fadeByte * (1.0 / 255.0);
#endif
#if NORMALS
    float normalRange = float((packed >> 8) & 255) * (1.0 / 255.0);
#endif
    float glow = float(packed & 255) / 255.0;
    float fade = 1.0;
#if PS_DEPTH_SOFTING
    float deviceDepth = tDepth.Sample(PointClampClamp, input.screen.xy);
    float sceneDepth = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + deviceDepth);
    float separation = sceneDepth - input.depth;
    if (separation < 0.0) discard;
#endif

    float3 uv = float3(input.uv, flags & 65535u);
    float4 texel = taDif.SampleLevel(LinearClampClamp, uv, 0);
    float4 color = texel * input.tint;
#if CUTOFF
    fade *= CutoffFade(texel.a, input.cutoff, cutoffLength, fadeByte, normalizedFade);
#endif
#if PREVIEW
    float3 lighting = cb_vDirectionalLightColor;
#else
    float3 lighting = input.light;
#if NORMALS
    if (flags & 0x00800000u)
    {
        color.rgb = texel.b * input.tint.rgb;
        lighting *= ParticleLighting(input, texel.rg, normalRange);
    }
#endif
#endif

#if PS_DEPTH_SOFTING
    float scale = cb_vInverseCameraRange.y * arrTechniquesPS[id].fSoftParticleBias;
    fade *= saturate((scale * separation) * (1.0 / 192.0));
#endif
    fade *= saturate((input.depth - cb_vInverseCameraRange.x) * (1.0 / 0.75));
    float brightness;
    color = BlendParticle(color, fade, flags, brightness);
#if PS_GLOW_MASKED
    if (flags & 0x10000000u)
    {
        float peak = max(max(color.r, color.g), color.b);
        peak *= peak;
        glow *= peak * peak;
    }
#endif
#if UNLIT
    bool unlit = (flags & 0x08000000u) != 0;
#endif
    lighting = lerp(lighting, 1.0, min(1.0, glow * 2.0));
    ParticleOutput output;
    output.color = float4(color.rgb * lighting, color.a);
#if UNLIT
    if (unlit) output.color.rgb = color.rgb;
#endif
#if FORWARD
    output.glow = float4(glow * brightness, 0, 0, color.a);
#endif
    return output;
}
