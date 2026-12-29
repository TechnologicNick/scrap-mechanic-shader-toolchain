// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"

SamplerState LinearClampClamp : register(s6);
Texture2D<float4> inputClouds : register(t0);
Texture2D<float> screenNoise : register(t1);
// SM_BINDINGS_END

#include "include/upsample_eight.hlsl"

float4 mainPS(
    float4 position : SV_Position0,
    float2 uv : UV0,
    float2 unscaledUv : UNSCALED_UV0
) : SV_Target0
{
    float2 offset = 0.75 * cb_vContainerPixelSize;
    float4 sum = UpsampleEight(inputClouds, uv, offset);
    float4 average = (1.0 / 12.0) * sum;
    float outputAlpha = sum.a < 9.0
        ? 0.75 * (average.a * average.a)
        : average.a;

    uint2 noisePixel = ((uint2)(uv * cb_vuViewportSize)) & 63;
    float noise = screenNoise.Load(uint3(noisePixel, 0));
    noise = noise * 0.005 - 0.0025;
    noise *= cb_vRenderScale.x * cb_vRenderScale.x;
    return float4(average.rgb + noise * average.a, outputAlpha);
}
