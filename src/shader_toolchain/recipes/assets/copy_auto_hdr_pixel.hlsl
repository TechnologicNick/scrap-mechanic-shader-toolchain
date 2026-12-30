// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"
#include "include/auto_hdr_abi.hlsl"

Texture2D<float3> tColor : register(t0);
// SM_BINDINGS_END

#include "include/hdr_decode.hlsl"

float3 mainPS(
    float4 position : SV_Position0, float2 unscaledUv : UNSCALED_UV0
) : SV_Target0
{
    uint2 sourcePixel = (uint2)(unscaledUv * cb_vuViewportSize);
    return ExpandHdrRange(tColor.Load(uint3(sourcePixel, 0)));
}
