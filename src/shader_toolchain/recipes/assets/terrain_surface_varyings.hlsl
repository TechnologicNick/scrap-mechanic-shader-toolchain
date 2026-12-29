struct TerrainSurface
{
    float4 position : SV_Position;
#if GBUFFER
#if SM_EDITOR_TERRAIN_SURFACE
    float2 weightUv : TEXCOORD1;
    float2 worldUv : TEXCOORD3;
    float4 color : TEXCOORD2;
    float3 normal : TEXCOORD4;
    float3 tangent : TEXCOORD5;
    float3 bitangent : TEXCOORD6;
#else
    float2 weightUv : UV0;
    float2 worldUv : WORLD_UV0;
    float3 color : COLOR0;
    nointerpolation uint tile : TILE_INDEX;
    float3 normal : TEXCOORD5;
    float3 tangent : TEXCOORD6;
    float3 bitangent : TEXCOORD7;
#endif
#endif
};
