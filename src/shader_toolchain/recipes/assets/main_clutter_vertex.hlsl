// A grass or ground-cover instance carries its terrain anchor, an octahedral
// ground normal, a random seed and a packed RGB tint with a slot in the low byte.
struct ClutterVertex
{
    float3 position : POSITION;
    float2 uv : TEXCOORD0;
    float3 normal : NORMAL;
#if VS_INPUT_TANGENTS
    float4 tangent : TANGENT;
#endif
    float2 anchor : WORLD_POSITION_XY;
    float4 terrain : WORLD_NORMAL_POSITION_Z;
    uint colorAndSlot : COLOR_INDEX;
};

uint HashInstance(uint seed)
{
    uint value = seed * 0x2c9277b5u + 0xac564b05u;
    value ^= value >> ((value >> 28) + 4);
    value *= 0x108ef2d9u;
    return value ^ (value >> 22);
}

float3 DecodeGroundNormal(float2 encoded)
{
    float2 xy = encoded * 2.0 - 1.0;
    float z = 1.0 - abs(xy.x) - abs(xy.y);
    float fold = saturate(-z);
    xy += xy >= 0.0 ? -fold : fold;
    return normalize(float3(xy, z));
}

#if VS_SLOPE_ROTATE
float3x3 SlopeFrame(float3 n)
{
    float factor = n.y * rcp(max(0.00001, 1.0 + n.z));
    float xy = -n.x * factor;
    float3 right = float3(n.z + n.y * factor, xy, -n.x);
    float3 forward = float3(xy, 1.0 - n.y * factor, -n.y);
    return float3x3(-right, -forward, n);
}
#endif

#if VS_WIND
float2 ClutterWind(float2 origin, float height)
{
    float2 scroll = -cb_vWind * cb_fTime;
    float gust = SimplexKernel(origin * 0.21 + scroll * 2.5) * 65.0 + 0.5;
    float sway = SimplexKernel(origin * 0.11 + scroll * 0.55) * 65.0 + 0.5;
    float force = (gust * sway) * 0.11 + sway;
    return (cb_vWind * height) * force;
}
#endif

#if VS_PUSH
float3 PushClutter(float3 offset, float3 anchor, float flexibility)
{
    float2 uv = (anchor.xy - cb_vPushMapPos) * cb_vPushMapScale;
    if (all(uv >= 0.01) && all(uv <= 0.99))
    {
        uint2 cell = uint2(uv * cb_uPushMapSize);
        float3 push = tPusher.Load(int3(cell, 0));
        float height = push.z * cb_fPushMapDepth + cb_fPushMapZ;
        float contact = 1.0 - min(1.0, abs(anchor.z - (1.0 + height)));
        float2 bend = (push.xy * 2.0 - 1.0) * saturate(offset.z);
        bend = (bend * contact) * 1.5;
        offset -= float3(bend, length(bend)) * flexibility;
    }
    return offset;
}
#endif

MaterialVaryings mainVS(ClutterVertex vertex)
{
    uint slot = vertex.colorAndSlot & 255;
    float3 origin = float3(vertex.anchor, vertex.terrain.x);
    float3 ground = DecodeGroundNormal(vertex.terrain.yz);
    uint random = HashInstance(uint(vertex.terrain.w));
    float angle = float(random & 65535) * (6.283185307 / 65535.0);
    float variance = vecClutterSlots[slot].fScaleVariance;
    float variation = variance * (float(random >> 16) * (2.0 / 65535.0)) - variance;
    float scale = variation * 0.25 + 0.25;
    float s, c;
    sincos(angle, s, c);
    float2 axis = float2(c, s) * scale;
    float2x2 rotate = float2x2(axis, -axis.y, axis.x);
    float3 local;
    local.xy = mul(rotate, vertex.position.xy);
    local.z = (vecClutterSlots[slot].fHeight * vertex.position.z) * scale;

    float3 offset = local;
#if VS_WIND
    offset.xy += ClutterWind(origin.xy, local.z) * 0.12;
#endif
#if VS_SLOPE_ROTATE
    float3x3 slope = SlopeFrame(ground);
    offset = mul(slope, offset);
#elif VS_SLOPE_SKEW
    offset.z -= dot(ground.xy, offset.xy) / ground.z;
#endif
#if VS_PUSH
#if VS_PUSH_PER_VERTEX
    float3 anchor = origin + local;
#else
    float3 anchor = float3(origin.xy, origin.z + 0.5);
#endif
    offset = PushClutter(offset, anchor, vecClutterSlots[slot].fInvStiffness);
#endif

    MaterialVaryings result;
    float3 world = origin + offset;
    result.position = mul(worldToViewProjection, float4(world, 1));
#if TRANSFER_VIEW_POSITION
    result.viewPosition = mul(worldToView, float4(world, 1)).xyz;
#endif
#if TRANSFER_UV0
    result.uv = vertex.uv;
#endif
#if TRANSFER_FILTER
    result.fade = abs(offset.z) < 0.1 ? 0.3 : 1.2;
#endif
#if TRANSFER_COLOR
    float3 paint = UnpackPaint(vertex.colorAndSlot).rgb;
    float noise = SimplexKernel(origin.xy * 1.5);
    float tint = noise * 10.4 + 0.96;
    result.color = paint * tint;
#if TRANSFER_OCCLUSION
    result.occlusion = min(0.7, abs(local.z) / (noise * 78.0 + 0.6));
#endif
#endif
#if TRANSFER_NORMAL
#if VS_GROUND_NORMAL
    float3 normal = ground;
#else
    float3 normal = vertex.normal * 2.0 - 1.0;
#if TRANSFER_TANGENTS
    float3 tangent = vertex.tangent.xyz * 2.0 - 1.0;
    float3 bitangent = cross(normal, tangent) * (vertex.tangent.w != 0 ? 1.0 : -1.0);
#endif
    normal.xy = mul(rotate, normal.xy);
#if TRANSFER_TANGENTS
    tangent.xy = mul(rotate, tangent.xy);
    bitangent.xy = mul(rotate, bitangent.xy);
#endif
#endif
#if VS_SLOPE_ROTATE
    normal = mul(slope, normal);
#if TRANSFER_TANGENTS
    tangent = mul(slope, tangent);
    bitangent = mul(slope, bitangent);
#endif
#endif
    result.normal = mul((float3x3)worldToView, normal);
#if TRANSFER_TANGENTS
    result.tangent = mul((float3x3)worldToView, tangent);
    result.bitangent = mul((float3x3)worldToView, bitangent);
#endif
#endif
    return result;
}
