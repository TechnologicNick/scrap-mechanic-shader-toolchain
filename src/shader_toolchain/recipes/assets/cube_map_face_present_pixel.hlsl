// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"

SamplerState PointClampClamp : register(s1);
Texture2D<float3> frameTexture : register(t0);
Texture2D<float> depthTexture : register(t1);
// SM_BINDINGS_END

#include "include/view_position.hlsl"
#include "include/probe_uv.hlsl"

float4 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float deviceDepth = depthTexture.SampleLevel(PointClampClamp, uv, 0.0);
    float depth = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + deviceDepth);
    float3 view = ReconstructViewPosition(uv, depth);
    float3 ray = mul((float3x3)viewToWorld, view);
    float3 frame = frameTexture.SampleLevel(PointClampClamp, uv, 0.0);
    return float4(frame, EncodeProbeDepth(length(ray)));
}
