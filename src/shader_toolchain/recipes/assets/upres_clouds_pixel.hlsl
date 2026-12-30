// SM_BINDINGS_BEGIN
cbuffer CB_SCALE : register(b0)
{
    float2 scale;
    float2 pixelSize;
    float2 resolution;
    float2 _padding;
}

SamplerState LinearClampClamp : register(s6);
Texture2D<float4> inputClouds : register(t0);
// SM_BINDINGS_END

float4 mainPS(
    float4 position : SV_Position0,
    float2 uv : UV0,
    float2 unscaledUv : UNSCALED_UV0
) : SV_Target0
{
    float2 sampleUv = unscaledUv * scale + 0.25 * pixelSize;
    sampleUv = min(sampleUv, scale - pixelSize);
    return inputClouds.SampleLevel(LinearClampClamp, sampleUv, 0.0);
}
