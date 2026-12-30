// SM_BINDINGS_BEGIN
#include "include/cluster_abi.hlsl"

StructuredBuffer<uint> sbVoxelLightIds : register(t0);
RWStructuredBuffer<uint> sbVolumetricIds : register(u0);
// SM_BINDINGS_END

// Merge every depth slice for this XY cell. Volumetrics use point and
// spot lights, so the two middle bytes and words 8..23 form the new record.
void MergeDepthSlices(uint sliceIndex)
{
    uint header = 0;
    uint masks[16] = {
        0, 0, 0, 0, 0, 0, 0, 0,
        0, 0, 0, 0, 0, 0, 0, 0
    };

    for (uint depth = 0; depth < cb_cluster.uClusterDepthLights; ++depth)
    {
        uint voxelIndex = depth * cb_cluster.uClusterSliceSize + sliceIndex;
        uint recordOffset = voxelIndex * 33;
        uint activeWords = (sbVoxelLightIds[recordOffset] >> 8) & 0xffff;
        header |= activeWords;
        uint firstWord = recordOffset + 9;
        while (activeWords != 0)
        {
            uint word = firstbitlow(activeWords);
            uint address = firstWord + word;
            activeWords ^= 1u << word;
            masks[word] |= sbVoxelLightIds[address];
        }
    }

    uint outputOffset = sliceIndex * 17;
    sbVolumetricIds[outputOffset] = header;
    while (header != 0)
    {
        uint word = firstbitlow(header);
        header ^= 1u << word;
        sbVolumetricIds[outputOffset + 1 + word] = masks[word];
    }
}

[numthreads(64, 1, 1)]
void mainCS(uint3 thread : SV_DispatchThreadID)
{
    if (thread.x < cb_cluster.uClusterSliceSize)
        MergeDepthSlices(thread.x);
}
