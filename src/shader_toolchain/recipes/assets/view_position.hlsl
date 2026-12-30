float2 ViewPlane(float2 uv)
{
#if COMPUTE_SHADER
    float2 screen = float2(uv.x, 1.0 - uv.y);
#else
    float2 screen = uv * float2(1.0, -1.0) + float2(0.0, 1.0);
#endif
    return cb_vNearFarViewCorner.zw * (screen * 2.0 - 1.0);
}

// A perspective view scales XY with depth. An orthographic view
// translates the view plane and only changes Z.
float3 PositionAtDepth(float2 corner, float depth)
{
#if ORTHO
    float3 position = float3(corner, -depth);
    position.xy += cb_vViewTranslate;
    return position;
#else
    return float3(corner * depth, -depth);
#endif
}

float3 ReconstructViewPosition(float2 uv, float depth)
{
    return PositionAtDepth(ViewPlane(uv), depth);
}
