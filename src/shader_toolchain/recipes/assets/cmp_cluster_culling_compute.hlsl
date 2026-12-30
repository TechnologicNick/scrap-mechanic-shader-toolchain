// SM_BINDINGS_BEGIN
#include "include/cluster_abi.hlsl"

cbuffer ClusterCulling : register(b1)
{
    uint4 cb_arrRanges[90];
    float4 cb_arrCullData[3066];
}

RWStructuredBuffer<uint> sbLightIds : register(u0);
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
static uint familyMasks[MASK_WORDS];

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
        sbLightIds[firstWord + word] = familyMasks[word];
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
    float3 axis = cb_arrCullData[record + 2].xyz;
    float distanceSq = dot(offset, offset);
    float projection = dot(offset, axis);
    float perpendicular = sqrt(max(0.01, distanceSq - projection * projection));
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

float2 SliceDepths(uint depthSlice)
{
    float2 depthIndices = float2(depthSlice, depthSlice + 1u);
    float2 depth = cb_cluster.vRcpVoxelDims.zz * depthIndices;
    return depth * depth * cb_cluster.fClusterRange + cb_cluster.fClusterNear;
}

ClusterBounds BuildClusterBounds(float2 depth, uint2 cell)
{
    float4 corners = float4(float2(cell), float2(cell + 1u));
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
    minimumXY = min(nearMinimum, farMinimum);
    float2 nearMaximum = max(nearCorners.xy, nearCorners.zw);
    maximumXY = max(farMaximum, nearMaximum);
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

struct LightRanges
{
    uint2 ambient;
    uint2 points;
    uint2 spots;
    uint2 probes;
};

LightRanges UnpackLightRanges(uint2 ranges)
{
    LightRanges lights;
    lights.ambient = LightRange(ranges, 0);
    lights.points = LightRange(ranges, 1);
    lights.spots = LightRange(ranges, 2);
    lights.probes = LightRange(ranges, 3);
    return lights;
}

uint CullCluster(ClusterBounds bounds, LightRanges lights, uint4 firstWord)
{
    uint header = 0;

    uint2 ambient = lights.ambient;
    for (uint ambientId = ambient.x; ambientId < ambient.y; ++ambientId)
    {
        if (SphereIntersectsCluster(cb_arrCullData[ambientId], bounds))
            AddMaskBit(header, 0, ambientId);
    }
    FlushMasks(firstWord.x, header, true);

    uint2 points = lights.points;
    uint record = cb_cluster.uAmbient + points.x;
    for (uint pointId = points.x; pointId < points.y; ++pointId)
    {
        float4 sphere = cb_arrCullData[record++];
        if (SphereIntersectsCluster(sphere, bounds))
            AddMaskBit(header, 8, pointId);
    }
    FlushMasks(firstWord.y, ExtractByte(header, 1), true);

    uint2 spots = lights.spots;
    record = cb_cluster.uAmbient_Point + spots.x * 4;
    for (uint spotId = spots.x; spotId < spots.y; ++spotId, record += 4)
    {
        CullSpot(bounds, record, spotId, header);
    }
    FlushMasks(firstWord.z, ExtractByte(header, 2), true);

    uint2 probes = lights.probes;
    record = cb_cluster.uAmbient_Point_Spot + probes.x * 4;
    for (uint probeId = probes.x; probeId < probes.y; record += 4, ++probeId)
    {
        CullProbe(bounds, record, probeId, header);
    }
    FlushMasks(firstWord.w, ExtractByte(header, 3), false);
    return header;
}

[numthreads(GROUP_SIZE_X, GROUP_SIZE_Y, 1)]
void mainCS(uint3 groupId : SV_GroupID, uint3 threadId : SV_GroupThreadID)
{
    uint slice = groupId.x;
    uint voxel = slice * (GROUP_SIZE_X * GROUP_SIZE_Y)
        + threadId.y * GROUP_SIZE_X + threadId.x;

    bool odd = (slice & 1u) != 0;
    uint4 pair = cb_arrRanges[slice >> 1];
    uint2 ranges = odd ? pair.zw : pair.xy;
    uint base = voxel * CLUSTER_RECORD_WORDS;
    uint header = 0;
    if (ranges.y != 0)
    {
        // One header followed by eight mask words per light family.
        uint4 firstWord = base + uint4(1, 9, 17, 25);
        familyMasks = (uint[MASK_WORDS])0;
        float2 depth = SliceDepths(slice);
        LightRanges lights = UnpackLightRanges(ranges);
        ClusterBounds bounds = BuildClusterBounds(depth, threadId.xy);
        header = CullCluster(bounds, lights, firstWord);
    }
    sbLightIds[base] = header;
}
