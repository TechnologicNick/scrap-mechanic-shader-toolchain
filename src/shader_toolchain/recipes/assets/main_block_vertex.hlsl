// The block mesh is a quarter-unit grid. Position.w selects a parent, a
// face and two corner bits. The low byte of the color word is the atlas layer.
struct BlockVertex
{
    int4 grid : POSITION;
    uint paint : COLORNORMALTILING;
};

MaterialVaryings mainVS(BlockVertex vertex)
{
    static const float3 normals[6] = {
        float3(-1, 0, 0), float3(1, 0, 0), float3(0, -1, 0),
        float3(0, 1, 0), float3(0, 0, -1), float3(0, 0, 1)
    };
    // U lies in the XY plane and V lies in the YZ plane.
    static const float4 uvAxes[6] = {
        float4(0, -1, 0, 1), float4(0, 1, 0, 1), float4(1, 0, 0, 1),
        float4(-1, 0, 0, 1), float4(-1, 0, 1, 0), float4(1, 0, 1, 0)
    };

    uint packed = vertex.grid.w;
    uint parent = packed & 1023u;
    uint face = (packed >> 10) & 7u;
    float4x4 placement = transformArray[parent];
    float4x4 modelView = mul(worldToView, placement);
    float3 normal = mul((float3x3)modelView, normals[face]);

    float2 u = uvAxes[face].xy;
    float2 v = uvAxes[face].zw;
    float3 cell = float3(vertex.grid.xyz);
    float3 local = cell * 0.25;
    // Extend each face by a tiny amount to cover cracks along its edges.
    float2 offset = (packed & uint2(0x4000, 0x8000)) ? 0.00004 : -0.00004;
    local.yz += v * offset.x;
    local.xy += abs(u) * offset.y;

    float3 view = mul(modelView, float4(local, 1)).xyz;
#if VS_DEPTH_PUSH_BACKSIDE
    view = PushBackFace(view, normal);
#endif
    MaterialVaryings result;
    result.position = mul(cb_xViewToProjection, float4(view, 1));
#if TRANSFER_VIEW_POSITION
    result.viewPosition = view;
#endif
#if TRANSFER_UV0
    float4 projected = cell.xyyz * float4(u, v);
    result.uv.xy = projected.xz + projected.yw;
    result.uv.z = float(vertex.paint & 255u);
#endif
#if TRANSFER_NORMAL
    result.normal = normal;
#endif
#if TRANSFER_TANGENTS
    result.tangent = mul((float3x3)modelView, float3(u, 0));
    result.bitangent = cross(normal, result.tangent);
#endif
#if TRANSFER_COLOR
#if VS_PICKING_BUFFER
    uint group = parent / 4;
    uint channel = parent - (group << 2);
    result.color = UnpackPaint(cb_arrPickingId[group][channel]);
#else
    uint3 rgb = uint3((vertex.paint >> 8) & 255, (vertex.paint >> 16) & 255, vertex.paint >> 24);
    result.color = float4(float3(rgb) / 255.0, 1.0);
#endif
#endif
#if TRANSFER_SCREEN_UV
    result.screen = ProjectScreenUv(result.position);
#endif
#if TRANSFER_FOG_COLOR
    float height = mul(placement, float4(local, 1)).z;
    result.fog = MaterialFog(height, length(view));
#endif
    return result;
}
