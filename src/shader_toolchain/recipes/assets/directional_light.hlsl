#if PS_DIRECTIONAL_LIGHT || SM_MATERIAL_SUN
// Ambient occlusion shifts the knee of the time-of-day lighting ramp.
// Distance gradually removes occlusion and fades to the far curve.
float SunResponse(float angle, float occlusion, float distance)
{
    float fade = min(1.0, distance * 0.004);
    float nearFactor = 1.0 - fade;
    float ao = lerp(occlusion, 1.0, fade);
    float ao2 = ao * ao;
    float farCurve = 0.4 * (ao2 * ao2);
    float nearCurve = lerp(0.4, 0.6, ao2);
    float knee = lerp(farCurve, nearCurve, nearFactor * nearFactor);
    float range = 1.0 - knee;
    float ramp = saturate(angle - knee) / range;
    // Deferred lighting scales by (1.2 - knee). Materials round (1 - knee)
    // first, then add 0.2. The two scales can differ by one float step.
#if SM_DEFERRED_LIGHT
    return lerp(knee, 1.2, ramp * ramp);
#else
    return ramp * ramp * (range + 0.2) + knee;
#endif
}

float3 DirectionalColor(float nDotL, float distance, float occlusion, float visibility)
{
    float angle = nDotL * 0.5 + 0.5;
    float brightness = SunResponse(angle, occlusion, distance);
    float2 uv = float2(cb_fTimeOfDay, saturate(angle));
    float3 sunlight = tLightColorMap.SampleLevel(LinearWrapClamp, uv, 0).rgb;
    float3 gradient = lerp(cb_vDirectionalShadowColor.rgb, sunlight, angle * visibility);
    return gradient * (cb_fDirectionalLightMapMul * brightness);
}
#endif
