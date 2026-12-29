// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"

SamplerState LinearClampClamp : register(s6);
Texture2D<float4> inputBloom : register(t0);
// SM_BINDINGS_END

#include "include/upsample_eight.hlsl"

float4 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float2 offset = cb_vPixelSizeMipDown * cb_vDownScaleing;
    return (1.0 / 12.0) * UpsampleEight(inputBloom, uv, offset);
}
