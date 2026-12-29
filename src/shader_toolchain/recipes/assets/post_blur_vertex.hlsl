// SM_BINDINGS_BEGIN
// SM_BINDINGS_END

#include "include/fullscreen_triangle.hlsl"

struct FullscreenVertexOutput
{
    float4 position : SV_Position0;
};

FullscreenVertexOutput triangleVS(uint vertexId : SV_VertexID0)
{
    FullscreenVertexOutput output;
    output.position = FullscreenPosition(vertexId);
    return output;
}
