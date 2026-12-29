// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"

SamplerState PointClampClamp : register(s1);
Texture2D<float4> inputColor : register(t0);
// SM_BINDINGS_END

#include "include/gaussian_blur.hlsl"

float4 mainHorizontalPS(float4 position : SV_Position0) : SV_Target0
{
    return float4(GaussianBlur(position.xy, false, true), 0.0);
}

float4 mainVerticalPS(float4 position : SV_Position0) : SV_Target0
{
    return float4(GaussianBlur(position.xy, true, true), 0.0);
}
