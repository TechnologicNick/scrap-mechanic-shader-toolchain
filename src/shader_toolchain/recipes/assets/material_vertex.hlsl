#if VS_PICKING_BUFFER
// Four parent IDs share a constant register in the picking pass.
float4 PickingColor(uint parent)
{
    uint group = parent / 4;
#if VS_SKIP_OPTIMIZATION
    uint channel = parent - 4u * group;
#else
    uint channel = parent - (group << 2);
#endif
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
float3 SkinVertex(float4 local, uint4 bones, float4 weights, bool tangentFrameNormal = false)
{
#if VS_SKIP_OPTIMIZATION
    // The unoptimized permutations use four row dot products per component
    // with an explicit multiply-add for each influence, starting at zero.
    float3 blended = 0.0;
    [unroll] for (uint i = 0; i < 4; ++i)
    {
        float4x4 bone = xBones[bones[i]];
        // Normals used in the cross product retain zxy order in these dots.
        // Keeping both operands in that order preserves the rounded sum.
        float3 posed;
        if (tangentFrameNormal)
        {
            posed = float3(dot(bone[0].zxyw, local.zxyw), dot(bone[1].zxyw, local.zxyw),
                           dot(bone[2].zxyw, local.zxyw));
        }
        else
        {
            posed = float3(dot(bone[0], local), dot(bone[1], local), dot(bone[2], local));
        }
        blended = mad(posed, weights[i], blended);
    }
    return blended;
#else
    float3 a = mul(xBones[bones.x], local).xyz;
    float3 b = mul(xBones[bones.y], local).xyz;
    float3 c = mul(xBones[bones.z], local).xyz;
    float3 d = mul(xBones[bones.w], local).xyz;
    return a * weights.x + b * weights.y + c * weights.z + d * weights.w;
#endif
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

#if VS_UV_ANIM && TRANSFER_UV0
float2 AnimationOffset(float frame)
{
    float columns = ceil(1.0 / uvAnimationFrame.x);
    float row = floor((frame + 0.5) / columns);
    return uvAnimationFrame.xy * float2(fmod(frame, columns), -row);
}
#endif
