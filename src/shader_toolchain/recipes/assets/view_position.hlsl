float2 ViewPlane(float2 uv)
{
#if COMPUTE_SHADER
    float2 screen = float2(uv.x, 1.0 - uv.y);
#else
    float2 screen = uv * float2(1.0, -1.0) + float2(0.0, 1.0);
#endif
    return cb_vNearFarViewCorner.zw * (screen * 2.0 - 1.0);
}

float3 ReconstructViewPosition(float2 uv, float depth)
{
    float2 corner = ViewPlane(uv);
#if ORTHO
    return float3(corner + cb_vViewTranslate, -depth);
#else
    return float3(corner * depth, -depth);
#endif
}
