// The ray marcher and denoiser use one channel per screen-space shadow.
// The upscaler writes four channels so the light pass can index them by light.
#if PS_SSS_COUNT == 1
typedef float ScreenShadows;
#elif PS_SSS_COUNT == 2
typedef float2 ScreenShadows;
#elif PS_SSS_COUNT == 3
typedef float3 ScreenShadows;
#elif PS_SSS_COUNT == 4
typedef float4 ScreenShadows;
#endif

// The same specular response controls the probe blend, GI ray spread
// and the size of the spatial filter in the full-resolution pass.
float IndirectShininess(float specular, float roughness)
{
    float gloss = 1.0 - pow(abs(roughness), 0.75);
    float reflectivity = saturate((gloss * specular) * 3.6);
    return min(1.0, max(0.0, reflectivity - 0.15) * (1.0 / 0.7));
}

// The GI hit cache and upscaled AO share the first channel. Cascade
// visibility uses the second. Form the differences in float32 because
// rounding 0.14 and 0.07 directly changes both coefficients by one ULP.
float2 HistoryResponse(float depth, float frameRateScale)
{
    float2 falloff = saturate(depth * float2(0.1, 0.5));
    float2 base = float2(0.75, 0.82);
    float2 delta = falloff * (0.96 - base.y) + (base.yy - base);
    return frameRateScale * delta + base;
}

// The denoiser reads this coefficient from its settings. The temporal
// and upscale passes interpolate it from the render resolution.
float HistoryToleranceScale(float resolution)
{
    return lerp(0.03, 0.01, resolution);
}

float DepthTolerance(float depth, float scale)
{
    return clamp((depth * depth) * scale, 0.01, 0.5);
}

// Distant surfaces can tolerate more camera translation before their
// history becomes unreliable. Both history filters use this falloff.
float CameraStability(float depth, float cameraMotion)
{
    float tolerance = max(0.01, pow(max(0.01, depth), 1.5) * 0.005);
    return 1.0 - min(1.0, cameraMotion / tolerance);
}

float NearHistoryWeight(float depth)
{
    return saturate((depth - 0.8) * 4.0) * 0.2 + 0.8;
}
