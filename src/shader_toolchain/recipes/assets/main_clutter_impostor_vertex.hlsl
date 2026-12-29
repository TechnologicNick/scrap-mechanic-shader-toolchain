// The pivot is at the base of the plant. Expand each anchor into a strip
// whose local axes face the viewer, with the terrain normal used for lighting.
ClutterBillboard mainVS(float2 anchor : WORLD_POSITION_XY, float4 terrain : WORLD_NORMAL_POSITION_Z,
                        uint colorAndSlot : COLOR_INDEX, uint corner : SV_VertexID)
{
    static const float4 quad[4] = {
        float4(-1, 2, 0, 1), float4(-1, 0, 0, 0),
        float4( 1, 2, 1, 1), float4( 1, 0, 1, 0)
    };
    uint slot = colorAndSlot & 255;
    uint random = HashInstance(uint(terrain.w));
    float variance = vecClutterSlots[slot].fScaleVariance;
    float scale = mad(variance, float(random >> 16) * (2.0 / 65535.0), 1.0 - variance);
    float2 size = (vecClutterSlots[slot].vSize * quad[corner].xy) * scale;

    float3 origin = float3(anchor, terrain.x);
    float3 toEye = normalize((viewToWorld._m03_m13_m23 - origin).yzx).zxy;
    float3 right = normalize(cross(toEye, float3(0, 0, 1)));
    float3 up = normalize(cross(right, toEye));
    float3 offset = right * size.x + up * size.y;

    float noise = SimplexKernel(anchor * 1.5);
    float3 ground = DecodeGroundNormal(terrain.yz);
    ClutterBillboard output;
    output.position = mul(worldToViewProjection, float4(origin + offset, 1));
    output.occlusion = abs(offset.z) / (noise * 78.0 + 0.6);
    output.viewNormal = mul((float3x3)worldToView, ground);
    output.uv = quad[corner].zw;
    output.tint = ClutterTint(colorAndSlot, noise);
    output.layer = slot;
    return output;
}
