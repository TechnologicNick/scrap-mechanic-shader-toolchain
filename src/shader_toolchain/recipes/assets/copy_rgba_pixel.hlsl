// SM_BINDINGS_BEGIN
#if PS_TO_BACKBUFFER
#include "include/projection_abi.hlsl"
#endif
SamplerState PointClampClamp : register(s1);
#if PS_R
Texture2D<float> inputColor : register(t0);
#elif PS_RG
Texture2D<float2> inputColor : register(t0);
#else
Texture2D<float4> inputColor : register(t0);
#endif
// SM_BINDINGS_END

float4 mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
#if PS_TO_BACKBUFFER
    uv *= cb_vPrevRenderScale;
#endif
#if PS_R
    float red = inputColor.SampleLevel(PointClampClamp, uv, 0.0);
    return float4(red.xxx, 1.0);
#elif PS_RG
    float2 pair = inputColor.SampleLevel(PointClampClamp, uv, 0.0);
    return float4(pair, 1.0, 1.0);
#else
    float4 color = inputColor.SampleLevel(PointClampClamp, uv, 0.0);
#if PS_G
    return float4(color.ggg, 1.0);
#elif PS_A
    return float4(color.aaa, 1.0);
#elif PS_RGB
    return float4(color.rgb, 1.0);
#else
    return color;
#endif
#endif
}
