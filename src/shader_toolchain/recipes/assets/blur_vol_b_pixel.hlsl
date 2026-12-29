#include "include/volumetric_blur.hlsl"

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float2 limit = cb_vRenderScale * 0.5 - cb_vPixelSizeMipDown;
    return FilterVolumetrics(uv, uv * 0.5, limit, 14.0, 3.5);
}
