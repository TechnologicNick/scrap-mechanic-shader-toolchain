#if (VERTEX_SHADER && TRANSFER_FOG_COLOR) || PS_LIGHT_MAP || VS_SHADOWS || SM_COMPOSITION
float FogRamp(float coordinate, float start, float inverseRange, float falloff)
{
    float t = saturate((coordinate - start) * inverseRange);
    return 1.0 - pow(1.0 - t, falloff);
}

float4 LayerFog(float height, float viewDistance, uint layer)
{
    float vertical = FogRamp(height, cb_fogs[layer].cb_fVerticalFogStart,
        cb_fogs[layer].cb_fVerticalFogInvRange,
        max(0.01, cb_fogs[layer].cb_fVerticalFogFalloff));
#if !SM_PARTICLES && !SM_COMPOSITION
    vertical = saturate(vertical);
#endif
    float4 heightFog = lerp(cb_fogs[layer].cb_vVerticalFogStartColor,
        cb_fogs[layer].cb_vVerticalFogEndColor, vertical);
    float fade = 1.0 - saturate(viewDistance * cb_fogs[layer].cb_fVerticalFogInvFade);
    float heightWeight = heightFog.a * (1.0 - fade * fade);

    float horizontal = FogRamp(viewDistance, cb_fogs[layer].cb_fFogStart,
        cb_fogs[layer].cb_fFogInvRange, max(0.0001, cb_fogs[layer].cb_fFogFalloff));
    float4 distanceFog = lerp(cb_fogs[layer].cb_vFogStartColor,
        cb_fogs[layer].cb_vFogEndColor, horizontal);
    float distanceWeight = distanceFog.a * saturate(viewDistance * cb_fogs[layer].cb_fFogInvFade);
    return float4(lerp(distanceFog.rgb, heightFog.rgb, heightWeight),
                  lerp(heightWeight, distanceWeight, horizontal));
}

float4 MaterialFog(float height, float viewDistance)
{
#if TERRAIN_WATER_UNDER_SURFACE
    const uint layer = 1;
#elif TERRAIN_WATER
    const uint layer = 0;
#else
    uint layer = uint(height < cb_fWaterFogHeight);
#endif
    return LayerFog(height, viewDistance, layer);
}
#endif

// Emissive materials attenuate nearby fog in proportion to their brightest channel.
float3 ApplyGlowFog(float3 color, float glow, float distance, float4 fog)
{
    float strength = glow * 0.35;
    float fade = 1.0 - min(1.0, 0.01 * distance);
    strength *= fade;
    float brightest = max(max(abs(color.r), abs(color.g)), abs(color.b));
    return lerp(color, fog.rgb, fog.a * (1.0 - strength * brightest));
}
