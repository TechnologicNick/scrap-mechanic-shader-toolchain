// SM_BINDINGS_BEGIN
cbuffer Cluster : register(b0)
{
    struct
    {
        uint uVoxelCount;
        uint uClusterSliceSize;
        float fClusterRange;
        float fClusterNearBias;
        uint uClusterWidth;
        uint uClusterDepthLights;
        uint uAmbient;
        uint uAmbient_Point;
        uint uAmbient_Point_Spot;
        uint uReflections;
        float fClusterMaxFarReflections;
        float fClusterMaxFarTotal;
        float3 vRcpVoxelDims;
        float fRcpClusterRange;
        float3 vVoxelDims;
        float fClusterNear;
        float2 vViewCorner;
        float2 vShadowAtlasDims;
        float2 vShadowAtlasPixelSize;
        float fClusterMaxFarLights;
        float fShadowAtlasAspect;
        uint uSSMask;
        float3 padding;
    } cb_cluster : packoffset(c0);
}

cbuffer ClusterCulling : register(b1)
{
    uint4 cb_arrRanges[90] : packoffset(c0);
    float4 cb_arrCullData[3066] : packoffset(c90);
}

RWStructuredBuffer<uint> clusteredLightIds : register(u0);
// SM_BINDINGS_END

static const uint CLUSTER_RECORD_WORDS = 33;
static const uint MASK_WORDS = 8;

struct ClusterBounds
{
    float3 center;
    float3 halfExtent;
    float radius;
};

uint ExtractByte(uint value, uint byteIndex)
{
    return (value >> (byteIndex * 8)) & 255u;
}

bool SphereIntersectsCluster(float4 sphere, ClusterBounds bounds)
{
    float3 outside = abs(bounds.center - sphere.xyz) - bounds.halfExtent;
    outside = max(0.0, outside);
    return dot(outside, outside) < sphere.w;
}

// Thread-private scratch. The header packs four bytes of active words.
// Reuse those eight words for each family and clear just the ones we wrote.
static uint familyMasks[MASK_WORDS] = {0, 0, 0, 0, 0, 0, 0, 0};

void AddMaskBit(inout uint header, uint firstBit, uint id)
{
    uint word = id >> 5;
    familyMasks[word] |= 1u << (id & 31u);
    header |= 1u << (firstBit + word);
}

void FlushMasks(uint firstWord, uint active, bool clearForNextFamily)
{
    while (active)
    {
        uint word = firstbitlow(active);
        active ^= 1u << word;
        clusteredLightIds[firstWord + word] = familyMasks[word];
        if (clearForNextFamily) familyMasks[word] = 0;
    }
}

// A spot must overlap both bounding spheres before the cone test.
void CullSpot(ClusterBounds bounds, uint record, uint id, inout uint header)
{
    if (!SphereIntersectsCluster(cb_arrCullData[record], bounds)) return;
    float4 sphere = cb_arrCullData[record + 1];
    if (!SphereIntersectsCluster(sphere, bounds)) return;

    float3 offset = bounds.center - sphere.xyz;
    float projection = dot(offset, cb_arrCullData[record + 2].xyz);
    float distanceSq = dot(offset, offset) - projection * projection;
    float perpendicular = sqrt(max(0.01, distanceSq));
    float2 scale = cb_arrCullData[record + 3].xy;
    if (scale.x * perpendicular - scale.y * projection < bounds.radius)
        AddMaskBit(header, 16, id);
}

bool InsidePlane(ClusterBounds bounds, float3 normal, float offset)
{
    return dot(bounds.center, normal) + offset < bounds.radius;
}

// For each axis, the two opposite planes share a normal. The second
// record stores the three offsets for the negative directions.
void CullProbe(ClusterBounds bounds, uint record, uint id, inout uint header)
{
    float4 x = cb_arrCullData[record];
    float3 opposite = cb_arrCullData[record + 1].xyz;
    float4 y = cb_arrCullData[record + 2];
    float4 z = cb_arrCullData[record + 3];
    if (!InsidePlane(bounds,  x.xyz, x.w)) return;
    if (!InsidePlane(bounds, -x.xyz, opposite.x)) return;
    if (!InsidePlane(bounds,  y.xyz, y.w)) return;
    if (!InsidePlane(bounds, -y.xyz, opposite.y)) return;
    if (!InsidePlane(bounds,  z.xyz, z.w)) return;
    if (InsidePlane(bounds, -z.xyz, opposite.z))
        AddMaskBit(header, 24, id);
}

ClusterBounds BuildClusterBounds(uint depthSlice, uint2 cell)
{
    float2 depthIndices = float2(depthSlice, depthSlice + 1u);
    float2 depth = cb_cluster.vRcpVoxelDims.zz * depthIndices;
    depth *= depth;
    depth = depth * cb_cluster.fClusterRange + cb_cluster.fClusterNear;

    float4 corners = float4(cell, cell + 1u);
    corners *= cb_cluster.vRcpVoxelDims.xyxy;
    corners = corners * float4(1.0, -1.0, 1.0, -1.0)
        + float4(0.0, 1.0, 0.0, 1.0);
    corners = corners * 2.0 - 1.0;
    corners *= cb_cluster.vViewCorner.xyxy;

    float2 minimumXY;
    float2 maximumXY;
#if defined(ORTHO)
    minimumXY = min(corners.xy, corners.zw);
    maximumXY = max(corners.xy, corners.zw);
#else
    float4 farCorners = corners * depth.y;
    float2 farMinimum = min(farCorners.xy, farCorners.zw);
    float2 farMaximum = max(farCorners.xy, farCorners.zw);
    float4 nearCorners = corners * depth.x;
    float2 nearMinimum = min(nearCorners.xy, nearCorners.zw);
    float2 nearMaximum = max(nearCorners.xy, nearCorners.zw);
    minimumXY = min(nearMinimum, farMinimum);
    maximumXY = max(nearMaximum, farMaximum);
#endif

    float3 minimum = float3(minimumXY, depth.x);
    float3 maximum = float3(maximumXY, depth.y);
    ClusterBounds bounds;
    bounds.halfExtent = (maximum - minimum) * 0.5;
    bounds.center = minimum + bounds.halfExtent;
    bounds.radius = length(bounds.halfExtent);
    return bounds;
}

// Each byte holds one family. The low word contains inclusive starts and
// the high word contains exclusive ends for this depth slice.
uint2 LightRange(uint2 ranges, uint family)
{
    return (ranges >> (family * 8)) & 255u;
}

uint CullCluster(ClusterBounds bounds, uint2 ranges, uint base)
{
    uint header = 0;

    uint2 ambient = LightRange(ranges, 0);
    for (uint id = ambient.x; id < ambient.y; ++id)
    {
        if (SphereIntersectsCluster(cb_arrCullData[id], bounds))
            AddMaskBit(header, 0, id);
    }
    FlushMasks(base + 1, header, true);

    uint2 points = LightRange(ranges, 1);
    uint record = cb_cluster.uAmbient + points.x;
    for (uint id = points.x; id < points.y; ++id, ++record)
    {
        if (SphereIntersectsCluster(cb_arrCullData[record], bounds))
            AddMaskBit(header, 8, id);
    }
    FlushMasks(base + 9, ExtractByte(header, 1), true);

    uint2 spots = LightRange(ranges, 2);
    record = cb_cluster.uAmbient_Point + spots.x * 4;
    for (uint id = spots.x; id < spots.y; ++id, record += 4)
    {
        CullSpot(bounds, record, id, header);
    }
    FlushMasks(base + 17, ExtractByte(header, 2), true);

    uint2 probes = LightRange(ranges, 3);
    record = cb_cluster.uAmbient_Point_Spot + probes.x * 4;
    for (uint id = probes.x; id < probes.y; ++id, record += 4)
    {
        CullProbe(bounds, record, id, header);
    }
    FlushMasks(base + 25, ExtractByte(header, 3), false);
    return header;
}

[numthreads(GROUP_SIZE_X, GROUP_SIZE_Y, 1)]
void mainCS(uint3 groupId : SV_GroupID, uint3 threadId : SV_GroupThreadID)
{
    uint slice = groupId.x;
    uint voxel = slice * (GROUP_SIZE_X * GROUP_SIZE_Y)
        + threadId.y * GROUP_SIZE_X + threadId.x;
    uint base = voxel * CLUSTER_RECORD_WORDS;

    uint4 pair = cb_arrRanges[slice >> 1];
    uint2 ranges = slice & 1u ? pair.zw : pair.xy;
    uint header = 0;
    if (ranges.y != 0)
    {
        ClusterBounds bounds = BuildClusterBounds(slice, threadId.xy);
        header = CullCluster(bounds, ranges, base);
    }
    clusteredLightIds[base] = header;
}
