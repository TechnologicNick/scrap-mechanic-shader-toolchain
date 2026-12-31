#if SM_EDITOR_TERRAIN_SURFACE
TerrainSurface mainVS(float3 normal : NORMAL, float height : HEIGHT,
                      float4 color : COLOR, uint id : SV_VertexID)
#else
TerrainSurface mainVS(float2 heights : HEIGHT, float4 slopes : NORMAL,
                      uint4 color : COLOR, uint id : SV_VertexID)
#endif
{
    TerrainSurface output;
#if SM_EDITOR_TERRAIN_SURFACE
    uint row = id / cb_info.uWidth;
    float2 grid = float2(id - row * cb_info.uWidth, row);
    float2 world = grid * 2.0;
#if GBUFFER
    output.worldUv = grid * 0.5;
    output.weightUv = grid * cb_info.fUvScale;
    output.color = color.wzyx;
#endif
#else
    // Each tile carries a 24 x 24 grid. Edge vertices can switch both
    // height and slope to meet a neighbor at a different resolution.
    uint tile = id / 576;
    uint local = id - tile * 576;
    uint row = local / 24;
    float2 grid = float2(local - row * 24, row);
    float2 world = grid * arrTileInfo[tile].fScale + arrTileInfo[tile].vWorldPos;
    bool edge = (color.w & arrTileInfo[tile].uEdgeFlags) != 0;
    float height = edge ? heights.y : heights.x;
#if GBUFFER
    float2 slope = edge ? slopes.zw : slopes.xy;
    float3 normal = float3(slope, sqrt(1.0 - dot(slope, slope)));
    output.weightUv = grid / 23.0;
    output.worldUv = world * 0.25;
    output.color = float3(color.xyz) / 256.0;
    output.tile = tile;
#endif
#endif
    output.position = mul(worldToViewProjection, float4(world, height + 0.02, 1));
#if GBUFFER
    output.normal = mul((float3x3)worldToView, normal);
    output.tangent = cross(worldToView._m01_m11_m21, output.normal);
    output.bitangent = cross(output.normal, output.tangent);
#endif
    return output;
}
