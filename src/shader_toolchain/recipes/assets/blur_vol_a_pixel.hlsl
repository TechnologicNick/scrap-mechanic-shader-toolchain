#include "include/volumetric_blur.hlsl"

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    return FilterVolumetrics(uv, uv, cb_vUvLimitMipDown, 3.0, 1.5);
}
