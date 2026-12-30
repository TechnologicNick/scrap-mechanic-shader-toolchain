// SM_BINDINGS_BEGIN
cbuffer CB_VIEWPORT : register(b0)
{
    float4 vViewportMixfactor;
}

SamplerState sampleSampler : register(s3);
Texture2D<float4> sampleTexture : register(t0);
Texture2D<float4> mixTexture : register(t1);
// SM_BINDINGS_END

float4 mainPS(
    float4 position : SV_POSITION0,
    float4 tint : TEXCOORD0,
    float2 textureCoordinates : TEXCOORD1
) : SV_TARGET0
{
    float4 foreground = sampleTexture.SampleLevel(
        sampleSampler, textureCoordinates, 0.0
    );
    float3 tintedForeground = foreground.rgb * tint.rgb;
    if (foreground.a < vViewportMixfactor.z)
    {
        return float4(tintedForeground, tint.a * foreground.a);
    }

    float2 screenUv = position.xy / vViewportMixfactor.xy;
    float3 background = mixTexture.SampleLevel(
        sampleSampler, screenUv, 0.0
    ).rgb;
    background = vViewportMixfactor.w * background;
    return float4(lerp(background, tintedForeground, foreground.a), tint.a);
}
