float3 ReconstructViewPosition(float2 uv, float depth)
{
    float2 screen = uv * float2(1.0, -1.0) + float2(0.0, 1.0);
    float2 corner = cb_vNearFarViewCorner.zw * (screen * 2.0 - 1.0);
#if ORTHO
    return float3(corner + cb_vViewTranslate, -depth);
#else
    return float3(corner * depth, -depth);
#endif
}
