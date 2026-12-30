// SM_BINDINGS_BEGIN
cbuffer CB_COLOR : register(b0)
{
    float4 vSilhouetteInput;
}
// SM_BINDINGS_END

float4 mainPS(
    float4 position : SV_POSITION0,
    float2 textureCoordinates : TEXCOORD0,
    float4 vertexColor : TEXCOORD1,
    uniform Texture2D<float4> sampleTexture : register(t0),
    uniform SamplerState sampleSampler : register(s3)
) : SV_TARGET0
{
    float4 sampled = sampleTexture.SampleLevel(sampleSampler, textureCoordinates, 0.0);
    return lerp(sampled, float4(vSilhouetteInput.rgb, sampled.a), vSilhouetteInput.a);
}
