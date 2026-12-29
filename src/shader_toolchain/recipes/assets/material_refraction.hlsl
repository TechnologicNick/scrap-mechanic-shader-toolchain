#if TERRAIN_WATER && SM_CLUSTERED && SM_DETAILED_LIGHTING
// Under the surface, rays can reflect internally. The incident medium
// determines both the index ratio and the scale of the wave distortion.
float2 RefractWater(float2 uv, float depth, WaterWaves waves, float3 view, float fade)
{
#if TERRAIN_WATER_UNDER_SURFACE
    const float eta = 1.33;
    float2 distortion = min(20.0, 2000.0 * (waves.combined.xy * fade));
#else
    const float eta = 1.0 / 1.33;
    float2 distortion = min(10.0, 100.0 * waves.combined.xy);
#endif
    float facing = dot(waves.normal, view);
    float sin2 = 1.0 - facing * facing;
#if TERRAIN_WATER_UNDER_SURFACE
    // The bytecode squared the single-precision index before folding.
    float transmitted = sqrt(1.0 - sin2 * 1.768900156);
#else
    float transmitted = sqrt(1.0 - sin2 * (eta * eta));
#endif
    float2 ray = view.xy * eta + waves.normal.xy * (facing * -eta - transmitted);
#if TERRAIN_WATER_UNDER_SURFACE
    ray = sin2 <= 1.0 / (eta * eta) ? ray : 0.0;
#endif
    float amount = saturate((depth - 4.0) * 0.1) * cb_fProjectionScale;
    float2 offset = ray * ((amount * 0.25) / depth) + distortion;
    return (offset * cb_vContainerPixelSize) * cb_vRenderScale + uv;
}

#if !TERRAIN_WATER_UNDER_SURFACE
// Trace the sun to the bed. Interpolate between two wave scales four
// units apart along the light path to avoid a hard transition with depth.
float WaterCaustics(float2 bed, float height)
{
    float3 light = cb_vDirectionalLightToWaterWorld;
    float distance = light.z > 1.1920929e-7 ? height / light.z : 0.0;
    float shift = min((distance * distance) * 0.25, distance);
    float2 uv = (light.xy * shift + (cb_vWaterScroll + bed)) / cb_fWaterMapPatchSize;
    float layer = floor(distance * 0.25);
    float2 layers = float2(layer, layer + 1.0);
    float2 fade = 1.0 - saturate((layers - 2.0) * 0.01);
    float2 scale = max(0.1, 1.25 - (layers * fade) * 0.3);
    float3 falloff = float3(1, 2, 1) - saturate(distance * float3(0.1, 0.05, 0.02));
    float lod = falloff.x + falloff.x;
    float2 a = tWaterNormal.SampleLevel(LinearWrapWrap_s, uv * scale.x, lod);
    float2 b = tWaterNormal.SampleLevel(LinearWrapWrap_s, uv * scale.y, lod);
    float2 slope = lerp(a, b, (distance - layer * 4.0) * 0.25) * 2.0 - 1.0;
    float focus = pow(1.0 - min(1.0, abs(dot(slope, 1.0))), falloff.y);
    float intensity = falloff.z * (cb_fDirectionalLightIntensity * 0.0500000119 + 0.25);
    return intensity * focus;
}
#endif
#endif
