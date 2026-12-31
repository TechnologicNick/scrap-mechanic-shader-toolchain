// Make a camera-facing ribbon out of two triangles. Each vertex chooses
// one endpoint, the side of the ribbon and an edge of the source texture.
float3 RibbonRight(float3 center, float3 other)
{
    float3 view = normalize(0.5 * (center.zxy + other.zxy)).yzx;
    float3 along = normalize(other.yzx - center.yzx).zxy;
    float3 right = cross(view, along);
    float width = length(right);
    if (width < 0.001)
    {
        // Looking down the segment, use camera up instead of the view ray.
        right = cross(float3(0, 1, 0), along);
        width = max(0.0001, length(right.xz));
    }
    return right / width;
}

LineVaryings mainVS(float3 start : POSITION_A, float3 end : POSITION_B,
                    float4 color : COLOR, uint id : SV_VertexID)
{
    static const float3 corners[6] = {
        float3( 1, -1, 0), float3(-1, 0, 0), float3(-1, -1, 1),
        float3(-1, -1, 1), float3(-1, 0, 0), float3( 1,  0, 1)
    };
    static const bool reverse[6] = {true, false, true, true, false, false};
    float3 corner = corners[id];
    float3 center = reverse[id] ? start : end;
    float3 other = reverse[id] ? end : start;
    float3 otherView = mul(worldToView, float4(other, 1.0)).xyz;
    float4 view = mul(worldToView, float4(center, 1.0));
    float3 right = RibbonRight(view.xyz, otherView);
    view += float4(right * (corner.x * fLineWidth), 0.0);

    LineVaryings output;
    output.position = mul(cb_xViewToProjection, view);
    output.segmentLength = length(start - end);
    float repeats = output.segmentLength / (fLineWidth + fLineWidth);
    output.uv = float2((repeats * fTextureAspect) * corner.y, corner.z);
    output.along = -corner.y;
    output.color = color.wzy;
#if TRANSFER_SCREEN_UV
    float3 ndc = output.position.xyz / output.position.w;
    float3 screen = mad(ndc, float3(0.5, -0.5, 1.0), float3(0.5, 0.5, 0.0));
    output.screen = float3(cb_vRenderScale * screen.xy, screen.z);
#endif
    return output;
}
