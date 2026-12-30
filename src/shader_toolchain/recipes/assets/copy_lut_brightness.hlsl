float2 BarrelOffset(float2 centered)
{
    float radiusSquared = dot(centered, centered);
    return centered * mad(cb_fBarrelDistortionIntensity, radiusSquared, 1.0);
}

float3 SampleSceneColor(float2 uv)
{
#if PS_CHROMATIC
    float2 fringe = cb_vContainerPixelSize * cb_fChromaticAberrationIntensity;
#endif
#if PS_BARREL_DISTORTION
    float2 center = cb_vRenderScale * 0.5;
    float2 centered = uv - center;
    float2 warped = BarrelOffset(centered);
    float zoom = max(0.0001, 1.0 + cb_fZoom);
    warped *= 1.0 / zoom;
    uv = warped + center;
    #if PS_CHROMATIC
        // FXC uses div for the central sample and rcp for the two offsets.
        // Preserve the subtraction before translating back to texture space.
        float invZoom = rcp(zoom);
        float2 redOffset = BarrelOffset(centered + fringe) * invZoom - warped;
        float2 blueOffset = BarrelOffset(centered - fringe) * invZoom - warped;
    #endif
#elif PS_CHROMATIC
    float2 redOffset = fringe;
    float2 blueOffset = -fringe;
#endif
#if PS_CHROMATIC
    return float3(
        tColor.SampleLevel(LinearClampClamp, uv + redOffset, 0.0).r,
        tColor.SampleLevel(LinearClampClamp, uv, 0.0).g,
        tColor.SampleLevel(LinearClampClamp, uv + blueOffset, 0.0).b);
#else
    return tColor.SampleLevel(LinearClampClamp, uv, 0.0);
#endif
}

float FilmGrain(float2 unscaledUv)
{
    float animation = mad(cb_fRandom, 127.1, 23.45 * cb_fTime);
    float3 seed = unscaledUv.xyx
        * (float3)cb_vuViewportSize.xyx + animation;
    seed = frac(seed * float3(0.1031, 0.103, 0.0973));
    seed += dot(seed, seed.yzx + 33.33);
    float noise = frac((seed.x + seed.y) * seed.z) - 0.5;
    // Both lanes contribute the same noise sample.
    return dot(noise.xx, cb_fFilmGrainIntensity.xx);
}

float Vignette(float2 unscaledUv)
{
    float radius = length(unscaledUv - 0.5);
    float innerRadius = 1.0 - cb_fVignetteRadius;
    float normalized = max(0.0, (radius * 2.0 - innerRadius) * rcp(innerRadius));
    return cb_fVignetteIntensity
        * exp2((1.0 + cb_fVignetteSmoothness) * log2(normalized));
}

float3 mainPS(
    float4 position : SV_Position0,
    float2 uv : UV0,
    float2 unscaledUv : UNSCALED_UV0) : SV_Target0
{
#if PS_BLACK_BARS
    if (unscaledUv.y < cb_fBlackBar || (1.0 - cb_fBlackBar) < unscaledUv.y)
        return 0.0;
#endif

    float3 color = SampleSceneColor(uv);
#if PS_LUT_A
    float3 graded = tLutA.SampleLevel(LinearClampClamp, color, 0.0);
    #if PS_LUT_B
        float3 secondGrade = tLutB.SampleLevel(LinearClampClamp, color, 0.0);
        graded = lerp(graded, secondGrade, cb_fLutBlend);
    #endif
    color = graded;
#endif

    color = saturate((color - cb_fBrightnessBase) * cb_fBrightnessRangeRcp);
    color = pow(color, cb_fBrightness);

#if PS_FILM_GRAIN
    color += FilmGrain(unscaledUv);
#endif
#if PS_SCREEN_COLOR
    color = lerp(color, cb_vScreenColor * color, cb_fScreenColorIntensity);
    color = lerp(color, cb_vScreenColor, cb_fScreenColorIntensity);
#endif
#if PS_VIGNETTE
    color = mad(Vignette(unscaledUv), -color, color);
#endif
    return color;
}
