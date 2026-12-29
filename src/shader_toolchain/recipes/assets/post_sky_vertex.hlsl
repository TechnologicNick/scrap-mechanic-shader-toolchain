#include "include/fullscreen_triangle.hlsl"
#include "include/post_fxaa_abi.hlsl"

struct SkyVertexOutput
{
    float4 position : SV_Position;
    float2 uv : UV0;
    float2 unscaledUv : UNSCALED_UV0;
};

SkyVertexOutput triangleVS(uint vertexId : SV_VertexID)
{
    SkyVertexOutput output;
    output.position = FullscreenPosition(vertexId);
    output.uv = FullscreenUv(vertexId) * cb_vRenderScale;
    output.unscaledUv = FullscreenUv(vertexId);
    return output;
}
