#include "include/gaussian_blur.hlsl"

float4 mainHorizontalPS(
    float4 position : SV_Position0, float2 uv : UNSCALED_UV0
) : SV_Target0
{
    return float4(GaussianBlur(uv, false, false), 1.0);
}
