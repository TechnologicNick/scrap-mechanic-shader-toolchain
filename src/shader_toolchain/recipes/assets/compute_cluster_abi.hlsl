#if SHADOW_FEEDBACK
cbuffer Cluster : register(b1)
#else
cbuffer Cluster : register(b0)
#endif
{
    struct ClusterProperties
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
        float3 _padding;
    } cb_cluster : packoffset(c0);
}
