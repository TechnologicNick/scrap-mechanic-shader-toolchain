#if PS_PERM_VISUALIZATION
float4 HiddenHighlight(MaterialVaryings input, float depth)
{
    float2 depths = float2(depth, input.screen.z);
    float2 distance = cb_xViewToProjection._m23 / (depths + cb_xViewToProjection._m22);
    float behind = distance.y - distance.x - cb_visualization.fBehindOffset;
    float beyondNear = abs(input.viewPosition.z) - (cb_vNearFarViewCorner.x + 6.0);
    float visibility = 1.0 - saturate(behind * cb_visualization.fInvBehindDistance);
    visibility *= 1.0 - saturate(beyondNear * cb_visualization.fBehindInvDepthDistance);
    float stripe = abs(sin(450.0 * (input.screen.x * cb_fViewportAspect + input.screen.y)));
    return float4(cb_visualization.vBehindColor.rgb, visibility * pow(stripe, 6.0) * 0.9);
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
    float3 view = normalize(-input.viewPosition);
    float edge = 1.0 - dot(view, normal);
    float fadeStart = cb_visualization.fFadeDistance + cb_vNearFarViewCorner.x;
    float fade = saturate(length(input.viewPosition) - fadeStart);
    float rim = min(1.0, pow(max(0.001, edge) + (1.0 - fade) * 0.2, 8.0));

    float intensity = edge * 0.3 + rim;
    float opacity = max(0.2, fade);
#if !PS_SHADER_QUALITY_LOW
    float pulse = HighlightPulse(input, normal);
    float3 halfVector = normalize(view + cb_vDirectionalLightDirectionView);
    float highlight = pow(max(0.001, dot(halfVector, normal)), 120.0);
    intensity += highlight;
    intensity += pow(max(0.001, pulse), 35.0) * cb_visualization.fPulse;
    rim += highlight;
    opacity *= pulse;
#endif
    float4 tint = cb_visualization.vColor;
#if PS_VISUALIZATION_INSTANCED_COLOR
    tint *= float4(input.color.rgb, 0.5);
#endif
    intensity = clamp(intensity, 0.0, cb_visualization.fMaxSaturation);
    return float4(saturate(tint.rgb + intensity), (tint.a + rim) * opacity);
}

float4 commonPS(MaterialVaryings input) : SV_Target0
{
    TestCoverage(input);
    float depth = tDepth.Sample(PointClampClamp_s, input.screen.xy).r;
    float4 highlight;
    if (input.screen.z + 0.00005 < depth)
        highlight = HiddenHighlight(input, depth);
    else
        highlight = VisibleHighlight(input);
    return highlight;
}
#endif
