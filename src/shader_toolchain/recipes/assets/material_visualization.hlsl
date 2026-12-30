#if PS_PERM_VISUALIZATION
float4 HiddenHighlight(MaterialVaryings input, float depth)
{
    float stripe = abs(sin(450.0 * (input.screen.x * cb_fViewportAspect + input.screen.y)));
    float pattern = pow(stripe, 6.0);
    float beyondNear = abs(input.viewPosition.z) - (cb_vNearFarViewCorner.x + 6.0);
    float distanceFade = 1.0 - saturate(beyondNear * cb_visualization.fBehindInvDepthDistance);

    float2 depths = float2(depth, input.screen.z);
    float2 distance = cb_xViewToProjection._m23 / (depths + cb_xViewToProjection._m22);
    float behind = distance.y - distance.x - cb_visualization.fBehindOffset;
    float depthFade = saturate(behind * cb_visualization.fInvBehindDistance);
    float visibility = (1.0 - depthFade) * distanceFade;
    return float4(cb_visualization.vBehindColor.rgb, visibility * pattern * 0.9);
}

#if !PS_SHADER_QUALITY_LOW
float HighlightPulse(MaterialVaryings input, float3 normal)
{
    float height = mul(viewToWorld, float4(input.viewPosition, 1.0)).z;
    float slope = abs(mul((float3x3)viewToWorld, normal).z);
    float phase = height * cb_visualization.fPulseDir * (4.0 / 7.0) + cb_fTime * 0.6;
    float t = frac(phase + slope);
    t += (1.0 - min(1.0, 8.0 * t)) * slope;
    return 1.0 - t * cb_visualization.fPulse;
}
#endif

float4 VisibleHighlight(MaterialVaryings input)
{
    float3 normal = MaterialNormal(input);
    float pulse = 1.0;
    float pulseHighlight = 0.0;
#if !PS_SHADER_QUALITY_LOW
    pulse = HighlightPulse(input, normal);
    pulseHighlight = pow(max(0.001, pulse), 35.0) * cb_visualization.fPulse;
#endif

    float distance = length(input.viewPosition);
    float fadeStart = cb_visualization.fFadeDistance + cb_vNearFarViewCorner.x;
    float fade = saturate(distance - fadeStart);
    float nearFactor = 1.0 - fade;

    float3 view = normalize(-input.viewPosition);
    float edge = 1.0 - dot(view, normal);
    float rim = min(1.0, pow(max(0.001, edge) + nearFactor * 0.2, 8.0));

    float highlight = 0.0;
#if !PS_SHADER_QUALITY_LOW
    float3 halfVector = normalize(view + cb_vDirectionalLightDirectionView);
    highlight = pow(max(0.001, dot(halfVector, normal)), 120.0);
#endif

    float intensity = edge * 0.3 + rim + highlight + pulseHighlight;
    intensity = clamp(intensity, 0.0, cb_visualization.fMaxSaturation);

    float opacity = max(0.2, fade) * pulse;
    float4 tint = cb_visualization.vColor;
#if PS_VISUALIZATION_INSTANCED_COLOR
    tint.rgb *= input.color.rgb;
    tint.a *= 0.5;
#endif
    float3 color = saturate(tint.rgb + intensity);
    float alpha = tint.a + (rim + highlight);
    return float4(color, alpha * opacity);
}

float4 VisualizeMaterial(MaterialVaryings input)
{
    TestCoverage(input);
    float depth = tDepth.Sample(PointClampClamp, input.screen.xy).r;
    float4 highlight;
    if (input.screen.z + 0.00005 < depth)
        highlight = HiddenHighlight(input, depth);
    else
        highlight = VisibleHighlight(input);
    return highlight;
}
#endif
