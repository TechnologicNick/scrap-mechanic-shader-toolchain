// SM_BINDINGS_BEGIN
SamplerState PointClampClamp : register(s1);
Texture2D<float4> tIn : register(t0);
// SM_BINDINGS_END

float mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Depth
{
    return tIn.Sample(PointClampClamp, uv).x;
}
