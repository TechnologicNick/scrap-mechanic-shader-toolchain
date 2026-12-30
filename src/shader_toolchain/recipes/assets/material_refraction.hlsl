#if TERRAIN_WATER && SM_CLUSTERED && SM_DETAILED_LIGHTING
// Under the surface, rays can reflect internally. The incident medium
// determines both the index ratio and the scale of the wave distortion.
float2 RefractWater(float2 uv, WaterView eye, WaterWaves waves)
{
#if TERRAIN_WATER_UNDER_SURFACE
    const float eta = 1.33;
#else
    const float eta = 1.0 / 1.33;
#endif
    float sin2 = 1.0 - eye.nDotV * eye.nDotV;
#if TERRAIN_WATER_UNDER_SURFACE
    // Squaring the rounded index gives 0x3fe26b52. Folding eta * eta
    // directly in FXC rounds the radicand's coefficient one ULP lower.
    bool transmits = sin2 <= 1.0 / (eta * eta);
    const float etaSquared = 1.768900156;
    float transmitted = sqrt(1.0 - sin2 * etaSquared);
#else
    float transmitted = sqrt(1.0 - sin2 * (eta * eta));
#endif
    float2 ray = eye.toEye.xy * eta + (eye.nDotV * -eta - transmitted) * waves.normal.xy;
#if TERRAIN_WATER_UNDER_SURFACE
    ray = transmits ? ray : 0.0;
#endif
    float amount = saturate((eye.depth - 4.0) * 0.1) * cb_fProjectionScale;
    float scale = (amount * 0.25) / eye.depth;
#if TERRAIN_WATER_UNDER_SURFACE
    float2 distortion = min(20.0, 2000.0 * (waves.combined.xy * eye.fade.x));
#else
    float2 distortion = min(10.0, 100.0 * waves.combined.xy);
#endif
    float2 offset = ray * scale + distortion;
    return (offset * cb_vContainerPixelSize) * cb_vRenderScale + uv;
}

#if !TERRAIN_WATER_UNDER_SURFACE
// Trace the sun to the bed. Interpolate between two wave scales four
// units apart along the light path to avoid a hard transition with depth.
float CausticScale(float layer)
{
    float fade = 1.0 - saturate((layer - 2.0) * 0.01);
    return max(0.1, 1.25 - (layer * fade) * 0.3);
}

float WaterCaustics(float2 bed, float height)
{
    float3 light = cb_vDirectionalLightToWaterWorld;
    float2 origin = cb_vWaterScroll + bed;
    float distance = light.z > 1.1920929e-7 ? height / light.z : 0.0;
    float shift = min((distance * distance) * 0.25, distance);
    float2 hit = light.xy * shift + origin;
    float layer = floor(distance * 0.25);
    float scaleA = CausticScale(layer);
    float scaleB = CausticScale(layer + 1.0);
    float2 uv = hit / cb_fWaterMapPatchSize;
    float3 falloff = float3(1, 2, 1) - saturate(distance * float3(0.1, 0.05, 0.02));
    float lod = falloff.x + falloff.x;
    float2 a = tWaterNormal.SampleLevel(LinearWrapWrap, uv * scaleA, lod);
    float2 b = tWaterNormal.SampleLevel(LinearWrapWrap, uv * scaleB, lod);
    float2 slope = lerp(a, b, (distance - layer * 4.0) * 0.25) * 2.0 - 1.0;
    float focus = pow(1.0 - min(1.0, abs(dot(slope, 1.0))), falloff.y);
    float intensity = falloff.z * lerp(0.25, 0.30, cb_fDirectionalLightIntensity);
    return focus * intensity;
}
#endif
#endif
