// SM_BINDINGS_BEGIN
cbuffer CB_VIEWPORT : register(b0)
{
    float4 vBackgroundColor;
    float fArrayIndex;
}

SamplerState sampleSampler : register(s3);
Texture2DArray<float4> sampleTexture : register(t0);
// SM_BINDINGS_END

float4 mainPS(
    float4 position : SV_POSITION0,
    float4 tint : TEXCOORD0,
    float2 textureCoordinates : TEXCOORD1
) : SV_TARGET0
{
    float4 sampled = sampleTexture.Sample(
        sampleSampler, float3(textureCoordinates, fArrayIndex)
    );
    float uncovered = 1.0 - sampled.a;
    float4 filled = vBackgroundColor * uncovered + sampled;
    return tint * filled;
}
