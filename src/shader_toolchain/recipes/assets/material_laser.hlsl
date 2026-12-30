#if SM_LASER_PASS
#if PS_LASER_SCAN_LINES || PS_LASER_FOG
// The scan lines follow world height. Fog scrolls through all three axes.
float3 LaserWorldPosition(float3 viewPosition)
{
    return mul(viewToWorld, float4(viewPosition, 1)).xyz;
}
#endif

#if PS_LASER_SCAN_LINES
float LaserScanLines(float3 viewPosition)
{
    float height = LaserWorldPosition(viewPosition).z;
    float first = height + cb_fTime * cb_laser.fScanLineSpeed1;
    float second = height + cb_fTime * cb_laser.fScanLineSpeed2;
    float wave = max(0.0, sin(first * cb_laser.fScanLineFrequency1));
    float ramp = frac(second * cb_laser.fScanLineFrequency2);
    return wave * cb_laser.fScanLineIntensity1 + ramp * cb_laser.fScanLineIntensity2;
}
#endif

#if PS_LASER_FOG
float LaserFog(float3 viewPosition)
{
    float3 worldPosition = LaserWorldPosition(viewPosition);
    float3 scroll = worldPosition + cb_fTime * cb_laser.fFogScrollSpeed;
    float3 uv = scroll * cb_laser.fFogScaleRCP;
    float fog = tLaserFog.SampleLevel(LinearWrapWrap, uv, 0).r;
    float phase = frac(fog + cb_fTime * cb_laser.fFogLoopSpeed) - 0.5;
    float baseline = 1.0 - cb_laser.fFogMin;
    float wave = dot(abs(phase.xx), cb_laser.fFogMin.xx);
    return baseline + wave;
}
#endif

#if PS_LASER_DISTANCE_FADE
float LaserDistanceFade(float3 viewPosition)
{
    float distance = max(0.0, length(viewPosition) - cb_vNearFarViewCorner.x);
    float near = 1.0 - saturate((distance - cb_laser.fNearFadeEnd) * cb_laser.fInvNearDist);
    float far = 1.0 - saturate(distance * cb_laser.fInvFarDist);
    return far * (1.0 - near * near);
}
#endif

#if PS_PERM_TRANSPARANT_SURFACE && PS_LASER_REFRACTION_SCAN_LINES
float2 LaserRefraction(MaterialVaryings input, float3 view, float2 depths,
                       float edge, float lines, float fade, float mask)
{
#if PS_LASER_REFRACTION_TEXTURE
    float ripple = tLaserRefraction.Sample(PointWrapWrap, input.uv.xy).r + lines;
#else
    float ripple = lines;
#endif
    float distortion = edge * ripple;
#if PS_LASER_REFRACTION_DISPLACEMENT
    distortion += input.laserOffset;
#endif
    float2 ray = refract(view, distortion.xxx, cb_laser.fROI).xy;
    ray = ray * fade * mask;
    float2 scale = (cb_laser.fRefraction * cb_fProjectionScale) / depths;
    return (scale * ray) * cb_vContainerPixelSize * cb_vRenderScale;
}
#endif

ForwardOutput ShadeLaser(MaterialVaryings input)
{
#if PS_PERM_FORWARD || PS_PERM_TRANSPARANT_BEHIND
    TestSceneDepth(input.screen);
#endif
#if PS_LASER_MASK
    float mask = tLaserMask.Sample(LinearWrapWrap, input.uv.xy).r;
#if PS_ALPHA_CUTOFF
    if (mask < 0.1)
        discard;
#endif
#elif TRANSFER_LASER_MASK
    float mask = input.laserMask;
#else
    float mask = 1.0;
#endif

    float intensity = tLaser.Sample(LinearWrapWrap, input.uv.xy).r;
#if PS_LASER_FRESNEL
    float3 normal = MaterialNormal(input);
    float3 view = normalize(-input.viewPosition);
    float edge = max(0.0, 1.0 - abs(dot(normal, view)));
    intensity += pow(abs(edge * cb_laser.fFresnelIntensity), cb_laser.fFresnelExponent);
#endif
#if PS_LASER_INTERSECT
    float depth = tDepth.Sample(LinearWrapWrap, input.screen.xy).r;
    float2 depths = cb_xViewToProjection._m23 / (float2(depth, input.screen.z) + cb_xViewToProjection._m22);
    float separation = (depths.x - depths.y) / cb_laser.fIntersectHeight;
    intensity += max(0.0, 1.0 - abs(separation)) * cb_laser.fIntersectIntensity;
#endif
#if PS_LASER_SCAN_LINES
    float lines = LaserScanLines(input.viewPosition);
    intensity += lines;
#endif
#if PS_LASER_FOG
    intensity -= LaserFog(input.viewPosition) * cb_laser.fFogOpacity;
#endif

    float fade = 1.0;
#if PS_LASER_FADE
    float height = input.uv.y - cb_laser.fFadeValue;
    fade = saturate((height + cb_laser.fFadeRange) / cb_laser.fFadeRange);
#endif
    intensity = saturate(intensity);
    float4 beam = lerp(cb_laser.vBaseColor, cb_laser.vHighlightColor, intensity);
    float glow = cb_laser.fGlowStrength * intensity;

#if PS_PERM_TRANSPARANT_SURFACE
    float2 uv = input.screen.xy;
#if PS_LASER_REFRACTION_SCAN_LINES
    uv += LaserRefraction(input, view, depths, edge, lines, fade, mask);
#endif
#endif

    float3 color = beam.rgb * input.color.rgb;
    float alpha = beam.a * fade * mask;
#if PS_LASER_DISTANCE_FADE
    alpha *= LaserDistanceFade(input.viewPosition);
#endif

#if PS_PERM_TRANSPARANT_BEHIND
    return AccumulateBehind(color, alpha, input.screen.z, color);
#elif PS_PERM_TRANSPARANT_SURFACE
    // Add the beam to the refracted frame and retain the larger coverage.
    float4 frame = tFrame.Sample(LinearMirrorMirror, FrameUv(uv));
    color = alpha * color + frame.rgb;
    float coverage = max(frame.a, alpha);
    return WriteForward(color, glow * alpha, coverage);
#else
    return WriteForward(color, glow, alpha);
#endif
}
#endif
