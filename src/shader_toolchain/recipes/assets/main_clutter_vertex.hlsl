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

#if VS_SLOPE_ROTATE
float3x3 SlopeFrame(float3 n)
{
    float factor = n.y * rcp(max(0.00001, 1.0 + n.z));
    float yy = n.y * factor;
    float2 tilt = -n.xy;
    float xy = tilt.x * factor;
    float3 right = float3(n.z + yy, xy, tilt.x);
    float3 forward = float3(xy, 1.0 - yy, tilt.y);
    return float3x3(-right, -forward, n);
}
#endif

#if VS_WIND
float2 ClutterWind(float2 origin, float height)
{
    float2 scroll = -cb_vWind * cb_fTime;
    float gust = SimplexKernel(origin * 0.21 + scroll * 2.5);
    float sway = SimplexKernel(origin * 0.11 + scroll * 0.55);
    float2 wind = float2(gust, sway) * 65.0 + 0.5;
    float2 velocity = cb_vWind * height;
    float force = (wind.x * wind.y) * 0.11 + wind.y;
    return velocity * force;
}
#endif

#if VS_PUSH
float3 PushClutter(float3 offset, float3 anchor, float flexibility)
{
    float2 uv = PushMapUv(anchor.xy);
    if (InsidePushMap(uv))
    {
        PushContact push = ReadPushContact(tPusher, uv, anchor.z);
        float2 bend = push.bend * saturate(offset.z);
        bend = (bend * push.influence) * 1.5;
        offset.xy -= bend * flexibility;
        offset.z -= length(bend) * flexibility;
    }
    return offset;
}
#endif

MaterialVaryings mainVS(ClutterVertex vertex)
{
    float3 ground = DecodeOctNormal(vertex.terrain.yz);
    uint seed = uint(vertex.terrain.w);
    uint slot = vertex.colorAndSlot & 255;
    float3 origin = float3(vertex.anchor, vertex.terrain.x);

    // One hash supplies the heading in the low half and scale in the high half.
    uint random = HashInstance(seed);
    float angle = float(random & 65535) * (6.283185307 / 65535.0);
    float variance = vecClutterSlots[slot].fScaleVariance;
    float varianceSeed = float(random >> 16);
    float s, c;
    sincos(angle, s, c);
    float variation = variance * (varianceSeed * (2.0 / 65535.0)) - variance;
    float scale = variation * 0.25 + 0.25;
    s *= scale;
    c *= scale;
    float2x2 rotate = float2x2(c, s, -s, c);

    float3 local;
    local.xy = mul(rotate, vertex.position.xy);
    local.z = (vecClutterSlots[slot].fHeight * vertex.position.z) * scale;

#if TRANSFER_NORMAL
    // Wind and contact move the plant without changing its lighting frame.
#if VS_GROUND_NORMAL
    float3 normal = ground;
#else
    float3 normal = vertex.normal * 2.0 - 1.0;
#if TRANSFER_TANGENTS
    float3 tangent = mad(vertex.tangent.xyz, 2.0, -1.0);
    float3 bitangent = cross(normal, tangent) * TangentHandedness(vertex.tangent.w);
#endif
    normal.xy = mul(rotate, normal.xy);
#if TRANSFER_TANGENTS
    tangent.xy = mul(rotate, tangent.xy);
    bitangent.xy = mul(rotate, bitangent.xy);
#endif
#endif
#endif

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
#if TRANSFER_NORMAL && VS_SLOPE_ROTATE
    normal = mul(slope, normal);
#if TRANSFER_TANGENTS
    tangent = mul(slope, tangent);
    bitangent = mul(slope, bitangent);
#endif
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
    float3 world = offset + origin;
#if TRANSFER_FILTER
    result.fade = abs(offset.z) < 0.1 ? 0.3 : 1.2;
#endif
    result.position = mul(worldToViewProjection, float4(world, 1));
#if TRANSFER_VIEW_POSITION
    result.viewPosition = mul(worldToView, float4(world, 1)).xyz;
#endif
#if TRANSFER_UV0
    result.uv = vertex.uv;
#endif
#if TRANSFER_COLOR
    float noise = SimplexKernel(origin.xy * 1.5);
#if TRANSFER_OCCLUSION
    result.occlusion = min(0.7, abs(local.z) / (noise * 78.0 + 0.6));
#endif
#endif
#if TRANSFER_NORMAL
    result.normal = mul((float3x3)worldToView, normal);
#if TRANSFER_TANGENTS
    result.tangent = mul((float3x3)worldToView, tangent);
    result.bitangent = mul((float3x3)worldToView, bitangent);
#endif
#endif
#if TRANSFER_COLOR
    result.color = ClutterTint(vertex.colorAndSlot, noise);
#endif
    return result;
}
