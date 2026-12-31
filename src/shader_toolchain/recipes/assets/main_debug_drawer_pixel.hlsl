#if PS_VISUALIZATION
float StripePattern(float2 uv)
{
    float stripe = abs(sin(450.0 * (uv.x * cb_fViewportAspect + uv.y)));
    float square = stripe * stripe;
    return stripe * (square * square);
}
#endif

float4 mainPS(DebugVaryings input) : SV_TARGET0
{
#if PS_SOLID_COLOR
    return input.color;
#else
    float viewDepth = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + input.screen.z);
    float sceneDepth = tHzb.Sample(PointClampClamp, input.screen.xy);
#if PS_VISUALIZATION
    // Draw distant and occluded helpers as increasingly transparent stripes.
    float distancePastStart = abs(input.viewPosition.z) - (cb_vNearFarViewCorner.x + 6.0);
    float farFade = 1.0 - saturate(0.01 * distancePastStart);
    float depthFade = 1.0 - saturate(0.1 * (viewDepth - sceneDepth - 0.1));
    float stripedAlpha = (depthFade * farFade) * StripePattern(input.screen.xy) * 0.33;
    bool occluded = sceneDepth < viewDepth - 0.0125;
    return float4(input.color.rgb, occluded ? stripedAlpha : 0.33);
#else
    float visibility = 1.0 - saturate(5.0 * (viewDepth - sceneDepth));
    float alpha = visibility * 0.6 + 0.4;
    float brightness = max(0.6, alpha);
    return float4(input.color.rgb * brightness, input.color.a * alpha);
#endif
#endif
}
