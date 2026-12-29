#include "include/gaussian_blur.hlsl"

float4 mainVerticalPS(float4 position : SV_Position0) : SV_Target0
{
    return float4(GaussianBlur(position.xy, true, true), 0.0);
}
