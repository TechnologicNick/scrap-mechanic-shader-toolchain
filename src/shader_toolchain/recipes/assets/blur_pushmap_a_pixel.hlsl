#include "include/pushmap_blur.hlsl"

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    return BlurPushMap(uv);
}
