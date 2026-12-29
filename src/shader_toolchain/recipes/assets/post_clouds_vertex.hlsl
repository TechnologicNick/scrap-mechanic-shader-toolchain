#include "include/fullscreen_triangle.hlsl"

struct FullscreenVertexOutput
{
    float4 position : SV_Position0;
    float2 uv : UNSCALED_UV0;
};

FullscreenVertexOutput triangleVS(uint vertexId : SV_VertexID0)
{
    FullscreenVertexOutput output;
    output.position = FullscreenPosition(vertexId);
    output.uv = FullscreenUv(vertexId);
    return output;
}
