// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"
// SM_BINDINGS_END

#include "include/fullscreen_triangle.hlsl"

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
