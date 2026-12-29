// SM_BINDINGS_BEGIN
cbuffer cb : register(b0)
{
    float4 SMAA_RT_METRICS : packoffset(c0);
    float4 cb_vSubsampleIndices : packoffset(c1);
}

#if VERTEX_SHADER
#include "include/projection_abi.hlsl"
#elif PIXEL_SHADER
// SMAA's inline functions require both declarations, even when FXC
// removes the point sampler after selecting the pixel entry point.
SamplerState PointClampClamp_s : register(s1);
SamplerState LinearClampClamp_s : register(s6);
#if EDGE_DETECTION
Texture2D<float4> tColor : register(t0);
Texture2D<float4> tHzb : register(t1);
#elif BLENDING_WEIGHTS
Texture2D<float4> tEdge : register(t0);
Texture2D<float4> tArea : register(t1);
Texture2D<float4> tSearch : register(t2);
#else
Texture2D<float4> tColor : register(t0);
Texture2D<float4> tBlend : register(t1);
#endif
#endif
// SM_BINDINGS_END
