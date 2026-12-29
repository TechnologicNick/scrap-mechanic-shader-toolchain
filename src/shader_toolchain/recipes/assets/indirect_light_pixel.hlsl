void mainPS(float4 position : SV_Position0, float2 uv : UV0, float2 screenUv : UNSCALED_UV0,
            out float4 indirectAo : SV_Target0, out float hitCache : SV_Target1
#if PS_SSS_COUNT
            , out ScreenShadows shadows : SV_Target2
#endif
)
{
    float2 scaledUv = screenUv * cb_settings.vRenderScale;
    float2 halfPixel = float2(uint2(float2(cb_settings.vuSize) * scaledUv));
    uint2 pixel = uint2(halfPixel + halfPixel);
    float depth = tHzb.Load(int3(pixel >> 1, 1));
    if (depth >= cb_vNearFarViewCorner.y - 1.0)
    {
        indirectAo = float4(0.0, 0.0, 0.0, 1.0);
        hitCache = 1.0;
#if PS_SSS_COUNT
        shadows = 1.0;
#endif
        return;
    }

    IndirectLight light = EvaluateIndirectLight(screenUv, scaledUv, pixel, depth);
    indirectAo = light.colorAo;
    hitCache = light.hitCache;
#if PS_SSS_COUNT
    shadows = light.shadows;
#endif
}
