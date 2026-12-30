#if SHADOW_FEEDBACK || SM_DEFERRED_LIGHT || SM_CLUSTERED || VS_CLUSTER_LIGHT || SM_INDIRECT_CLUSTER || (PS_PERM_GFORWARD && PS_REFLECTION_AS_DIFFUSE && PS_REFLECTION_MULTI)
// Each voxel holds a header followed by 32 bitsets. The four bytes of the
// header describe ambient, point, spot and reflection words respectively.
struct MaterialCluster
{
    uint header;
    uint firstWord;
};

uint ClusterVoxel(float2 uv, float depth)
{
    float slice = depth * cb_cluster.fRcpClusterRange + cb_cluster.fClusterNearBias;
    uint z = (uint)floor(cb_cluster.vVoxelDims.z * (1.0 / rsqrt(slice)));
    uint2 tile = (uint2)(uv * cb_cluster.vVoxelDims.xy);
    uint voxel = tile.y * cb_cluster.uClusterWidth + tile.x;
    return voxel + z * cb_cluster.uClusterSliceSize;
}

MaterialCluster FindClusterByUv(float2 uv, float depth)
{
    uint voxel = ClusterVoxel(uv, depth);
    MaterialCluster cluster;
    cluster.header = sbVoxelLightIds[voxel * 33];
    cluster.firstWord = voxel * 33 + 1;
    return cluster;
}

#if !SHADOW_FEEDBACK && !SM_DEFERRED_LIGHT && !SM_PARTICLES && !SM_INDIRECT_CLUSTER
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

#if (SM_CLUSTERED && PS_WATER) || VS_CLUSTER_LIGHT
void AmbientLights(MaterialCluster cluster, float3 viewPosition, float3 normal,
                   float depth, inout float3 strongest)
{
    float range = cb_vInverseCameraRange.x * depth;
    float fade = 1.0 - saturate((1.0 / 0.15) * range);
    uint words = cluster.header & 0xffu;
    while (words)
    {
        uint word = TakeBit(words);
        uint bits = sbVoxelLightIds[cluster.firstWord + word];
        while (bits)
        {
            uint id = word * 32 + TakeBit(bits);
            float3 offset = cb_arrAmbient[id].vPosition - viewPosition;
            float radius = saturate(length(offset) * cb_arrAmbient[id].fRcpRadius);
            float facing = dot(normalize(offset), normal);
#if PS_WATER
            facing = abs(facing);
#endif
            facing = facing * 0.5 + 0.5;
            float radiusSquared = radius * radius;
            float intensity = (1.0 - radiusSquared * radiusSquared) * cb_arrAmbient[id].fIntensity * fade;
            float3 color = (intensity * facing) * cb_arrAmbient[id].vColor;
            strongest = max(strongest, color);
        }
    }
}
#endif

#if SM_DEFERRED_LIGHT || SM_CLUSTERED || VS_CLUSTER_LIGHT
// The upper three bytes store RGB. Bit zero selects independent addition
// instead of the channel-wise maximum used for ambient illumination.
float3 LightBytes(uint packed)
{
    return float3(packed >> 24, (packed >> 16) & 255, (packed >> 8) & 255);
}

void BlendLocalLight(uint packed, float3 color, inout float3 strongest, inout float3 additive)
{
    if (packed & 1u)
        additive += max(color, 0.0);
    else
        strongest = max(strongest, color);
}
#endif

#if SM_CLUSTERED || VS_CLUSTER_LIGHT
float PointIntensity(uint id, float3 viewPosition, out float3 direction)
{
    float3 offset = cb_arrPoint[id].vPosition - viewPosition;
    float distance = length(offset);
    direction = offset / max(0.001, distance);
    float radius = saturate(distance * cb_arrPoint[id].fRcpRadius);
    float fade = 1.0 - pow(max(0.01, radius), cb_arrPoint[id].fFalloffFactor);
    return min(cb_arrPoint[id].fMaxIntensity, cb_arrPoint[id].fIntensity * fade);
}
#endif
#endif
