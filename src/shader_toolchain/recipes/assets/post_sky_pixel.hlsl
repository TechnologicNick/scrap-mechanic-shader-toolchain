float4 mainPS(float4 position : SV_Position, float2 uv : UV0,
              float2 unscaledUv : UNSCALED_UV0) : SV_Target0
{
    float3 viewRay = SkyViewRay(unscaledUv);
    float3 worldRay = SkyWorldRay(viewRay);
    float dither = 0.0;
#if PS_DITHER
    uint2 pixel = uint2(uv * float2(cb_vuViewportSize)) & 63;
    dither = tScreenNoise.Load(uint3(pixel, 0)) * 0.05 - 0.025;
    dither *= cb_vRenderScale.x * cb_vRenderScale.x;
#endif
    return float4(SkyColor(viewRay, worldRay, dither), 1.0);
}
