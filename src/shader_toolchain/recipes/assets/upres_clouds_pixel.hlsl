// SM_BINDINGS_BEGIN
cbuffer CB_SCALE : register(b0)
{
    float2 cb_vScale;
    float2 cb_vPixelSize;
    float2 cb_vRes;
    float2 __padd011;
}

SamplerState LinearClampClamp : register(s6);
Texture2D<float4> tIn : register(t0);
// SM_BINDINGS_END

float4 mainPS(
    float4 position : SV_Position0,
    float2 uv : UV0,
    float2 unscaledUv : UNSCALED_UV0
) : SV_Target0
{
    float2 sampleUv = unscaledUv * cb_vScale + 0.25 * cb_vPixelSize;
    sampleUv = min(sampleUv, cb_vScale - cb_vPixelSize);
    return tIn.SampleLevel(LinearClampClamp, sampleUv, 0.0);
}
