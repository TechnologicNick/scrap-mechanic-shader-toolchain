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
    uint z = (uint)floor((1.0 / rsqrt(slice)) * cb_cluster.vVoxelDims.z);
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

// Read one occupied word from the selected header byte. Indices span the
// whole voxel. Each light or probe list owns eight words (256 indices).
uint TakeClusterWord(MaterialCluster cluster, inout uint words, out uint firstId)
{
    uint word = firstbitlow(words);
    uint address = cluster.firstWord + word;
    words ^= 1u << word;
    uint bits = sbVoxelLightIds[address];
    firstId = word * 32;
    return bits;
}

uint TakeClusterId(uint firstId, inout uint bits)
{
    uint bit = firstbitlow(bits);
    uint id = firstId + bit;
    bits ^= 1u << bit;
    return id;
}

#if (SM_CLUSTERED && PS_WATER) || VS_CLUSTER_LIGHT
void AmbientLights(MaterialCluster cluster, float3 viewPosition, float3 normal,
                   float depth, inout float3 strongest)
{
    float range = cb_vInverseCameraRange.x * depth;
    uint words = cluster.header & 0xffu;
    float fade = 1.0 - saturate((1.0 / 0.15) * range);
    while (words)
    {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
        {
            uint id = TakeClusterId(firstId, bits);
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
float3 ScaleLightBytes(uint packed, float scale)
{
    return float3((packed >> 24) * scale,
                  ((packed >> 16) & 255) * scale,
                  ((packed >> 8) & 255) * scale);
}

float3 LightBytes(uint packed)
{
    return ScaleLightBytes(packed, 1.0);
}

void BlendLocalLight(uint packed, float3 color, inout float3 strongest, inout float3 additive)
{
    if (packed & 1u)
        additive += max(color, 0.0);
    else
        strongest = max(strongest, color);
}
#endif

#if SM_CLUSTERED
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
