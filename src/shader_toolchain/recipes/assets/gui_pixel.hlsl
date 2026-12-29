// SM_BINDINGS_BEGIN
cbuffer CB_TEXTURE_DATA : register(b0)
{
    float4 backgroundColor : packoffset(c0);
    float arrayIndex : packoffset(c1);
}

SamplerState guiSampler : register(s3);
Texture2D<float4> guiTexture : register(t0);
// SM_BINDINGS_END

float4 mainPS_Untextured(
    float4 position : SV_Position0, float4 color : TEXCOORD0
) : SV_Target0
{
    return color;
}

float4 mainPS_Textured(
    float4 position : SV_Position0,
    float4 color : TEXCOORD0,
    float2 uv : TEXCOORD1
) : SV_Target0
{
    return color * guiTexture.SampleLevel(guiSampler, uv, 0.0);
}

// A single channel modulates coverage. A two-channel texture also
// supplies a grayscale value for the three color channels.
float4 mainPS_TexturedL8(
    float4 position : SV_Position0,
    float4 color : TEXCOORD0,
    float2 uv : TEXCOORD1
) : SV_Target0
{
    float coverage = guiTexture.SampleLevel(guiSampler, uv, 0.0).r;
    return color * float4(1.0, 1.0, 1.0, coverage);
}

float4 mainPS_TexturedL8A8(
    float4 position : SV_Position0,
    float4 color : TEXCOORD0,
    float2 uv : TEXCOORD1
) : SV_Target0
{
    float2 luminanceAlpha = guiTexture.SampleLevel(guiSampler, uv, 0.0).rg;
    return color * float4(luminanceAlpha.xxx, luminanceAlpha.y);
}

float4 mainPS_TexturedBackground(
    float4 position : SV_Position0,
    float4 color : TEXCOORD0,
    float2 uv : TEXCOORD1
) : SV_Target0
{
    float4 sampled = guiTexture.SampleLevel(guiSampler, uv, 0.0);
    float uncovered = 1.0 - sampled.a;
    float4 filled = backgroundColor * uncovered + sampled;
    return color * filled;
}
