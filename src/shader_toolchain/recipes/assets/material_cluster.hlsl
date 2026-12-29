#if SM_DEFERRED_LIGHT || SM_CLUSTERED || (PS_PERM_GFORWARD && PS_REFLECTION_AS_DIFFUSE && PS_REFLECTION_MULTI)
// Each voxel holds a header followed by 32 bitsets. The four bytes of the
// header describe ambient, point, spot and reflection words respectively.
struct MaterialCluster
{
    uint header;
    uint firstWord;
};

MaterialCluster FindClusterByUv(float2 uv, float depth)
{
    float slice = depth * cb_cluster.fRcpClusterRange + cb_cluster.fClusterNearBias;
    uint z = (uint)floor(cb_cluster.vVoxelDims.z * (1.0 / rsqrt(slice)));
    uint2 tile = (uint2)(uv * cb_cluster.vVoxelDims.xy);
    uint voxel = tile.y * cb_cluster.uClusterWidth + tile.x;
    voxel += z * cb_cluster.uClusterSliceSize;

    MaterialCluster cluster;
    cluster.header = sbVoxelLightIds[voxel * 33];
    cluster.firstWord = voxel * 33 + 1;
    return cluster;
}

#if !SM_DEFERRED_LIGHT
MaterialCluster FindMaterialCluster(MaterialVaryings input, float depth)
{
    float2 uv = input.screen.xy;
#if !PS_REFLECTION_AS_DIFFUSE
    uv *= cb_vInvRenderScale;
#endif
    return FindClusterByUv(uv, depth);
}
#endif

uint TakeBit(inout uint mask)
{
    uint bit = firstbitlow(mask);
    mask ^= 1u << bit;
    return bit;
}
#endif
