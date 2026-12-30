// SM_BINDINGS_BEGIN
cbuffer CB_TEXTURE_DATA : register(b0)
{
    float4 vBackgroundColor;
    float fArrayIndex;
}
// SM_BINDINGS_END

float4 mainPS_Untextured(
    float4 position : SV_POSITION0, float4 color : TEXCOORD0
) : SV_TARGET0
{
    return color;
}

float4 mainPS_Textured(
    float4 position : SV_POSITION0,
    float4 color : TEXCOORD0,
    float2 uv : TEXCOORD1,
    uniform Texture2D<float4> sampleTexture : register(t0),
    uniform SamplerState sampleSampler : register(s3)
) : SV_TARGET0
{
    return color * sampleTexture.SampleLevel(sampleSampler, uv, 0.0);
}

// A single channel modulates coverage. A two-channel texture also
// supplies a grayscale value for the three color channels.
float4 mainPS_TexturedL8(
    float4 position : SV_POSITION0,
    float4 color : TEXCOORD0,
    float2 uv : TEXCOORD1,
    uniform Texture2D<float4> sampleTexture : register(t0),
    uniform SamplerState sampleSampler : register(s3)
) : SV_TARGET0
{
    float coverage = sampleTexture.SampleLevel(sampleSampler, uv, 0.0).r;
    return color * float4(1.0, 1.0, 1.0, coverage);
}

float4 mainPS_TexturedL8A8(
    float4 position : SV_POSITION0,
    float4 color : TEXCOORD0,
    float2 uv : TEXCOORD1,
    uniform Texture2D<float4> sampleTexture : register(t0),
    uniform SamplerState sampleSampler : register(s3)
) : SV_TARGET0
{
    float2 luminanceAlpha = sampleTexture.SampleLevel(sampleSampler, uv, 0.0).rg;
    return color * float4(luminanceAlpha.xxx, luminanceAlpha.y);
}

float4 mainPS_TexturedBackground(
    float4 position : SV_POSITION0,
    float4 color : TEXCOORD0,
    float2 uv : TEXCOORD1,
    uniform Texture2D<float4> sampleTexture : register(t0),
    uniform SamplerState sampleSampler : register(s3)
) : SV_TARGET0
{
    float4 sampled = sampleTexture.SampleLevel(sampleSampler, uv, 0.0);
    float uncovered = 1.0 - sampled.a;
    float4 filled = vBackgroundColor * uncovered + sampled;
    return color * filled;
}
