// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"

SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
Texture2D<float4> inputColor : register(t0);
// SM_BINDINGS_END

#include "include/gaussian_blur.hlsl"

float4 mainDownsamplePS(float4 position : SV_Position0, float2 uv : UV0)
    : SV_Target0
{
    float2 offset = cb_vContainerPixelSize;
    float3 sum = inputColor.SampleLevel(LinearClampClamp, uv - offset, 0.0).rgb;
    sum = inputColor.SampleLevel(
        LinearClampClamp, uv + float2(offset.x, -offset.y), 0.0
    ).rgb + sum;
    sum = sum + inputColor.SampleLevel(
        LinearClampClamp, uv + float2(-offset.x, offset.y), 0.0
    ).rgb;
    sum = inputColor.SampleLevel(LinearClampClamp, uv + offset, 0.0).rgb + sum;
    return float4(0.25 * sum, 1.0);
}

float4 mainHorizontalPS(
    float4 position : SV_Position0, float2 uv : UNSCALED_UV0
) : SV_Target0
{
    return float4(GaussianBlur(uv, false, false), 1.0);
}

float4 mainVerticalPS(
    float4 position : SV_Position0, float2 uv : UNSCALED_UV0
) : SV_Target0
{
    return float4(GaussianBlur(uv, true, false), 1.0);
}
