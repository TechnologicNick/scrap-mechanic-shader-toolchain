// SM_BINDINGS_BEGIN
#include "include/hdr_abi.hlsl"

SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
Texture2D<float3> bloomTexture : register(t0);
Texture2D<float3> frameTexture : register(t1);
// SM_BINDINGS_END

#include "include/hdr_decode.hlsl"

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float3 frame = frameTexture.SampleLevel(PointClampClamp, uv, 0.0);
    float3 bloom = bloomTexture.SampleLevel(LinearClampClamp, uv, 0.0);
    float3 combined = 0.2 * bloom + DecodeHdrColor(frame);
    return pow(abs(combined), 1.0 / 2.2);
}
