#if PS_PERM_OVERLAY
// Opaque depth rejects overlay fragments. The hierarchical view distance
// drives a separate fade (or a second hard mask) behind world geometry.
float2 OverlayUv(float2 pixel)
{
    return pixel / float2(cb_vuViewportSize);
}

void TestOverlayDepth(float depth, float2 scaledUv)
{
    if (depth < tDepth.SampleLevel(LinearClampClamp_s, scaledUv, 0).r)
        discard;
}

#if PS_OVERLAY_DEPTH_FADE || PS_OVERLAY_DEPTH_MASK
bool BehindGeometry(float depth, float2 scaledUv, float depthOffset)
{
    float sceneDistance = tHzb.SampleLevel(LinearClampClamp_s, scaledUv, 0);
    float viewDistance = cb_xViewToProjection._m23 / (cb_xViewToProjection._m22 + depth);
    return sceneDistance < viewDistance - depthOffset;
}
#endif
#endif
