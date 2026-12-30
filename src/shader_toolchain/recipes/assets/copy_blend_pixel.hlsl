// SM_BINDINGS_BEGIN
cbuffer CB_PARAMS : register(b0)
{
    struct
    {
        float fBlend;
        float3 __padd0;
    } cb_param;
}

SamplerState PointClampClamp : register(s1);
Texture2D<float4> tA : register(t0);
Texture2D<float4> tB : register(t1);
// SM_BINDINGS_END

float4 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float4 second = tB.SampleLevel(PointClampClamp, uv, 0.0);
    float4 first = tA.SampleLevel(PointClampClamp, uv, 0.0);
    return lerp(first, second, cb_param.fBlend);
}
