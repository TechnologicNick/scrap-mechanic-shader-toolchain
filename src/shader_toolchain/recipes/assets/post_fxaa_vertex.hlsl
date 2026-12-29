// SM_BINDINGS_BEGIN
#include "include/projection_abi.hlsl"
// SM_BINDINGS_END

#include "include/fullscreen_triangle.hlsl"

struct FxaaVertexOutput
{
    float4 position : SV_Position0;
    float4 uv : UV0;
};

FxaaVertexOutput mainVS(uint vertexId : SV_VertexID0)
{
    FxaaVertexOutput output;
    output.position = FullscreenPosition(vertexId);

    float2 centerUv = FullscreenUv(vertexId) * cb_vRenderScale;
    output.uv.xy = centerUv;
    output.uv.zw = centerUv - 0.75 * cb_vContainerPixelSize;
    return output;
}
