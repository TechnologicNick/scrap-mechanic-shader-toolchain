// SM_BINDINGS_BEGIN
SamplerState LinearClampClamp : register(s6);
Texture2D<float4> tIn : register(t0);
// SM_BINDINGS_END

float3 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    return tIn.SampleLevel(LinearClampClamp, uv, 0.0).rgb;
}
