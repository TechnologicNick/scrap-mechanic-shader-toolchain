struct TerrainVertex
{
    uint2 xy : POSITION0;
    uint z : POSITION1;
    float2 normal : NORMAL;
    uint materials : MATERIAL;
    int4 lod : LODDATA;
};

float3 ChunkPosition(TerrainVertex vertex)
{
    float3 local = float3(vertex.xy, vertex.z) * (1.0 / 126.0);
#if VS_LOD || VS_TESS
    local -= 0.5;
    uint sides = vertex.lod.x & 63u;
    uint adjacent = vertex.lod.x & cb_uBlockAdjacencyMask & 63u;
#if VS_TESS
    bool sameLevel = (vertex.lod.x & 192u) == (cb_uBlockAdjacencyMask & 192u);
    if (sides != 0 && sameLevel && adjacent != 0)
        local += float3(vertex.lod.yzw) * (1.0 / 256.0);
#else
    if (sides != 0 && adjacent == sides)
        local += float3(vertex.lod.yzw) * (1.0 / 128.0);
#endif
    return local + cb_vWorldPosition;
#else
    return local + cb_vWorldPosition - 0.5;
#endif
}

#if MAX_MATERIAL_COUNT > 1
int PaletteSlot(uint surface)
{
    return cb_arrSurfaceToPalette[surface >> 2][surface & 3u];
}

// A vertex mixes two surfaces, but a triangle can touch up to six.
// Resolve their slots in the chunk palette before interpolation.
void VertexWeights(uint packed, inout TerrainVaryings output)
{
    uint first = (packed >> 20) & 63u;
    uint second = packed >> 26;
    float blend = float((packed >> 10) & 255u) / 255.0;
    int secondSlot = PaletteSlot(second);
    int firstSlot = PaletteSlot(first);
    float weights[MAX_MATERIAL_COUNT] = (float[MAX_MATERIAL_COUNT])0;
    weights[firstSlot] = 1.0 - blend;
    weights[secondSlot] = blend;
    output.weights.xy = float2(weights[0], weights[1]);
#if MAX_MATERIAL_COUNT >= 3
    output.weights.z = weights[2];
#endif
#if MAX_MATERIAL_COUNT >= 4
    output.weights.w = weights[3];
#endif
#if MAX_MATERIAL_COUNT == 5
    output.extra = weights[4];
#elif MAX_MATERIAL_COUNT == 6
    output.extra = float2(weights[4], weights[5]);
#endif
}
#endif

TerrainVaryings mainVS(TerrainVertex vertex)
{
    TerrainVaryings output = (TerrainVaryings)0;
    float3 world = ChunkPosition(vertex);
    float3 view = mul(worldToView, float4(world, 1)).xyz;
#if DEPTH
    // Push the depth surface away from the viewer along the view ray.
    float distance = length(view);
    float bias = min(1.0, distance * 0.1) * 0.5 + 0.25;
    view += (view / distance) * bias;
#else
    output.normal = DecodeOctNormal(vertex.normal);
    output.world = world;
    output.view = view;
    output.edge = float(vertex.materials & 255u) / 255.0;
#if MAX_MATERIAL_COUNT == 1
    output.surface = int(vertex.materials >> 26);
#else
    VertexWeights(vertex.materials, output);
#endif
#endif
    output.position = mul(cb_xViewToProjection, float4(view, 1));
    return output;
}
