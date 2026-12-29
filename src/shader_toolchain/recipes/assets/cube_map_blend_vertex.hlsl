#include "include/fullscreen_triangle.hlsl"
#include "include/post_fxaa_abi.hlsl"

struct VertexOutput
{
    float4 position : SV_Position;
    float2 uv : UV0;
};

VertexOutput triangleVS(uint vertexId : SV_VertexID)
{
    VertexOutput output;
    output.position = FullscreenPosition(vertexId);
    output.uv = FullscreenUv(vertexId) * cb_vRenderScale;
    return output;
}
