// SM_BINDINGS_BEGIN
SamplerState sampleSampler : register(s3);
Texture3D<float4> sampleTexture : register(t0);
// SM_BINDINGS_END

float4 mainPS(
    float4 position : SV_POSITION0,
    float4 tint : TEXCOORD0,
    float2 textureCoordinates : TEXCOORD1
) : SV_TARGET0
{
    float4 sampled = sampleTexture.Sample(
        sampleSampler, float3(textureCoordinates, 0.0)
    );
    return tint * sampled;
}
