struct TerrainVaryings
{
    float4 position : SV_Position;
#if GBUFFER
    float3 normal : TEXCOORD0;
    float3 world : TEXCOORD1;
    float3 view : TEXCOORD2;
#if MAX_MATERIAL_COUNT == 1
    nointerpolation int surface : TEXCOORD3;
#elif MAX_MATERIAL_COUNT == 2
    float2 weights : TEXCOORD3;
#elif MAX_MATERIAL_COUNT == 3
    float3 weights : TEXCOORD3;
#else
    float4 weights : TEXCOORD3;
#if MAX_MATERIAL_COUNT == 5
    float extra : TEXCOORD4;
#elif MAX_MATERIAL_COUNT == 6
    float2 extra : TEXCOORD4;
#endif
#endif
    float edge : EDGE;
#endif
};
