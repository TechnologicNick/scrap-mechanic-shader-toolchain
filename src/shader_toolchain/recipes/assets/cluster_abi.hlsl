// Exact declaration recovered from DXBC reflection.
struct ClusterInfo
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
    float3 _padd;
};

#if SHADOW_FEEDBACK
cbuffer Cluster : register(b1)
#elif COMPUTE_SHADER
cbuffer Cluster : register(b0)
#else
cbuffer Cluster : register(b6)
#endif
{
    ClusterInfo cb_cluster;
}
