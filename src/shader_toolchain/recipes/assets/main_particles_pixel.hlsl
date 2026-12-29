struct ParticleOutput
{
    float4 color : SV_Target0;
#if FORWARD
    float4 glow : SV_Target1;
#endif
};

#if CUTOFF
float CutoffFade(float alpha, float cutoff, uint packed)
{
    float length = float(packed >> 24);
    float fade = float((packed >> 16) & 255);
    float width = max(0.00001, (fade * (1.0 / 255.0) - 1.0 / 255.0) * (255.0 / 254.0));
    float edge = saturate(abs(alpha - cutoff) - length * (0.5 / 255.0));
    return fade >= 1.0 ? max(0.0, 1.0 - edge / width) : 1.0;
}
#endif

#if NORMALS
// Atlas RG stores a normal in the billboard frame. Blue carries intensity.
float ParticleLighting(ParticleVaryings input, float2 encoded, uint packed)
{
    float2 xy = encoded * (508.0 / 255.0) - 1.0;
    float3 normal;
    normal.z = sqrt(max(0.0, 1.0 - dot(xy, xy)));
    normal.x = dot(input.tangent.yx * float2(1, -1), xy);
    normal.y = dot(input.tangent, xy);
    float facing = dot(normalize(input.lightDirection), normalize(normal)) * 0.5 + 0.5;
    float strength = float((packed >> 8) & 255) * (1.0 / 255.0);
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
    brightness = alpha;
#if PS_ADDITIVE_BLEND || PS_BLEND_ADD
    if (!(flags & 0x00100000u))
    {
        float4 additive = float4(color.rgb * fade, 0.0);
        brightness = (additive.r + additive.g + additive.b) * (1.0 / 3.0);
#if PS_BLEND_ADD
#if PS_ADDITIVE_BLEND
        if (flags & 0x00200000u)
#endif
        {
            additive = lerp(additive, premultiplied, color.a);
            brightness = lerp(brightness, alpha, additive.a);
        }
#endif
        return additive;
    }
#endif
    return premultiplied;
}

ParticleOutput mainPS(ParticleVaryings input)
{
    uint id = input.techniqueId;
    uint flags = arrTechniquesPS[id].uData;
    uint packed = arrTechniquesPS[id].uCutoffLengthFade_NormalRange_GlowStrength;
    float glow = float(packed & 255) / 255.0;
    float fade = 1.0;
#if PS_DEPTH_SOFTING
    float deviceDepth = tDepth.Sample(PointClampClamp_s, input.screen.xy);
    float sceneDepth = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + deviceDepth);
    float separation = sceneDepth - input.depth;
    if (separation < 0.0) discard;
    float scale = cb_vInverseCameraRange.y * arrTechniquesPS[id].fSoftParticleBias;
    fade = saturate((separation * scale) * (1.0 / 192.0));
#endif

    float3 uv = float3(input.uv, flags & 65535u);
    float4 texel = taDif.SampleLevel(LinearClampClamp_s, uv, 0);
    float4 color = texel * input.tint;
#if CUTOFF
    fade *= CutoffFade(texel.a, input.cutoff, packed);
#endif
#if PREVIEW
    float3 lighting = cb_vDirectionalLightColor;
#else
    float3 lighting = input.light;
#if NORMALS
    if (flags & 0x00800000u)
    {
        color.rgb = texel.b * input.tint.rgb;
        lighting *= ParticleLighting(input, texel.rg, packed);
    }
#endif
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
    lighting = lerp(lighting, 1.0, min(1.0, glow * 2.0));
    ParticleOutput output;
    output.color = float4(color.rgb * lighting, color.a);
#if UNLIT
    if (flags & 0x08000000u) output.color.rgb = color.rgb;
#endif
#if FORWARD
    output.glow = float4(brightness * glow, 0, 0, color.a);
#endif
    return output;
}
