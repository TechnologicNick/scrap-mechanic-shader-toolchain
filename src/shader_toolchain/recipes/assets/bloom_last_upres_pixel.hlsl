// SM_BINDINGS_BEGIN
#include "include/hdr_abi.hlsl"

SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
Texture2D<float3> bloomTexture : register(t0);
Texture2D<float3> frameTexture : register(t1);
// SM_BINDINGS_END

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    const float gamma = 2.2;
    float3 frame = saturate(frameTexture.SampleLevel(PointClampClamp, uv, 0.0));
    frame = pow(frame, hdr.exponent);
    frame = saturate(hdr.inverseRange * (frame - hdr.baseValue));
    float3 linearFrame = pow(frame, gamma);

    float3 bloom = bloomTexture.SampleLevel(LinearClampClamp, uv, 0.0);
    float3 combined = 0.2 * bloom + linearFrame;
    return pow(abs(combined), 1.0 / gamma);
}
