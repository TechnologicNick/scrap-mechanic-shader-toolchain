// SM_BINDINGS_BEGIN
SamplerState PointClampClamp : register(s1);
Texture2D<float3> tTransparentColor : register(t0);
Texture2D<float2> tTransparentAlphaWeight : register(t1);
// SM_BINDINGS_END

float4 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float3 color = tTransparentColor.SampleLevel(PointClampClamp, uv, 0.0);
    float2 alphaWeight = tTransparentAlphaWeight.SampleLevel(
        PointClampClamp, uv, 0.0
    );
    float4 accumulation = float4(color, alphaWeight.x);
    accumulation = alphaWeight.y != 0.0
        ? accumulation / alphaWeight.y
        : accumulation;
    return saturate(float4(accumulation.rgb * accumulation.a, accumulation.a));
}
