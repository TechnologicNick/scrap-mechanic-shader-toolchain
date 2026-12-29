// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"
#include "include/perframe_abi.hlsl"

SamplerState PointClampClamp_s : register(s1);
Texture2D<float4> tLight : register(t0);
Texture2D<float4> tDepth : register(t1);
// SM_BINDINGS_END

#define SM_COMPOSITION 1
#include "include/view_position.hlsl"
#include "include/material_fog.hlsl"

float3 mainPS(float4 position : SV_Position, float2 uv : UV0) : SV_Target0
{
    float deviceDepth = tDepth.SampleLevel(PointClampClamp_s, uv, 0.0).r;
    float depth = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + deviceDepth);
    float3 view = ReconstructViewPosition(uv, depth);
    float height = mul(viewToWorld, float4(view, 1.0)).z;
    float4 fog = MaterialFog(height, length(view));
    float3 light = tLight.SampleLevel(PointClampClamp_s, uv, 0.0).rgb;
    return lerp(light, fog.rgb, fog.a);
}
