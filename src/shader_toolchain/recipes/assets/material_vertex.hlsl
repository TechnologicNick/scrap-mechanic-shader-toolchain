float3 DecodeVertexNormal(float3 packed)
{
    return mad(packed, 2.0, -1.0);
}

#if TRANSFER_TANGENTS
void DecodeTangentFrame(float4 packedTangent, float3 normal, out float3 tangent, out float3 bitangent)
{
    // The fourth component selects the handedness of the rest frame.
    tangent = mad(packedTangent.xyz, 2.0, -1.0);
    bitangent = cross(normal, tangent) * (bool(packedTangent.w) ? 1.0 : -1.0);
}
#endif

#if TRANSFER_OCCLUSION
float VertexOcclusion(float4 color)
{
#if VS_OCCLUSION_CHANNEL_G
    return color.g;
#else
    return color.r;
#endif
}
#endif

#if VS_PICKING_BUFFER
// Four parent IDs share a constant register in the picking pass.
float4 PickingColor(uint parent)
{
    uint group = parent / 4;
    uint channel = parent - (group << 2);
    return UnpackPaint(cb_arrPickingId[group][channel]);
}
#endif

#if VS_DEPTH_PUSH_BACKSIDE
float3 PushBackFace(float3 view, float3 normal, float distance = 0.0002)
{
    float back = dot(normal, -view) < 0.0 ? 1.0 : 0.0;
    return view - (normal * back) * distance;
}
#endif

#if VS_SKEL_ANIM
// Blend transformed values so position includes the four translations while
// tangent-frame vectors only see the bone basis. The weights are already scaled.
float3 SkinVertex(float4 local, uint4 bones, float4 weights)
{
    float3 a = mul(xBones[bones.x], local).xyz;
    float3 b = mul(xBones[bones.y], local).xyz;
    float3 c = mul(xBones[bones.z], local).xyz;
    float3 d = mul(xBones[bones.w], local).xyz;
    return a * weights.x + b * weights.y + c * weights.z + d * weights.w;
}
#endif

#if VS_WAVE || VS_WAVE_NO_SCALE
float3 WaveOffset(float3 position, float3 normal, float scale)
{
    float time = cb_fTime * cb_wave.fSpeed;
    float3 phase = (position * scale) * float3(63, 51, 124) + time * float3(13.5, 10, 7);
    // Keep the weighted sum scalar. A vector expression contracts to dp3.
    float3 wave;
    wave.x = sin(phase.x) * scale;
    wave.y = cos(phase.y) * scale;
    wave.z = sin(phase.z) * scale;
    float amplitude = mad(wave.y, 0.092, wave.x * 0.125);
    amplitude = mad(wave.z, 0.103, amplitude);
    return normal * (amplitude * cb_wave.fStrength);
}
#endif
