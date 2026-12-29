#include "include/gaussian_blur.hlsl"

float4 mainVerticalPS(
    float4 position : SV_Position0, float2 uv : UNSCALED_UV0
) : SV_Target0
{
    return float4(GaussianBlur(uv, true, false), 1.0);
}
