#include "include/gaussian_blur.hlsl"

float4 mainHorizontalPS(float4 position : SV_Position0) : SV_Target0
{
    return float4(GaussianBlur(position.xy, false, true), 0.0);
}
