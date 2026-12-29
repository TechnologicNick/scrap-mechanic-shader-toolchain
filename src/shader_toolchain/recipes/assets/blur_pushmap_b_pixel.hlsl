#include "include/pushmap_blur.hlsl"

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float3 push = BlurPushMap(uv);
    float2 screen = uv * 2.0 - 1.0;
    float edgeDistance = 1.0 - max(abs(screen.x), abs(screen.y));
    float weight = saturate(5.0 * edgeDistance);

    // Fade back to neutral displacement in the outer 10% of the map.
    return float3(weight * (push.xy - 0.5) + 0.5, 1.0 - push.z);
}
