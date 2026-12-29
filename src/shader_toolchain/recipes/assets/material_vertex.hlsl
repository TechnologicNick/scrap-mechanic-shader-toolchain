// The instance stores the high byte first, including the picking ID.
float4 UnpackPaint(uint rgba)
{
    float4 bytes = float4((rgba >> 24) & 255, (rgba >> 16) & 255, (rgba >> 8) & 255, rgba & 255);
#if VS_SKIP_OPTIMIZATION
    return bytes / 255.0;
#elif VS_LASER_DISPLACEMENT
    // The zero case also keeps FXC from fusing the byte scale with the
    // subsequent laser emission. Rounding the paint first matters here.
    return rgba == 0u ? 0.0 : bytes * (1.0 / 255.0);
#else
    return bytes * (1.0 / 255.0);
#endif
}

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
    return float2(fmod(frame, columns), -row) * uvAnimationFrame.xy;
}
#endif

#if TRANSFER_SCREEN_UV
float3 ProjectScreenUv(float4 clipPosition)
{
    float3 ndc = clipPosition.xyz / clipPosition.w;
    float3 screen = mad(ndc, float3(0.5, -0.5, 1.0), float3(0.5, 0.5, 0.0));
    return float3(screen.xy * cb_vRenderScale, screen.z);
}
#endif

#if TRANSFER_FOG_COLOR
float FogRamp(float coordinate, float start, float inverseRange, float falloff)
{
    float t = saturate((coordinate - start) * inverseRange);
    return 1.0 - pow(1.0 - t, falloff);
}

float4 VertexFog(float height, float viewDistance)
{
    uint layer = uint(height < cb_fWaterFogHeight);
    float vertical = FogRamp(height, cb_fogs[layer].cb_fVerticalFogStart,
        cb_fogs[layer].cb_fVerticalFogInvRange,
        max(0.01, cb_fogs[layer].cb_fVerticalFogFalloff));
    float4 heightFog = lerp(cb_fogs[layer].cb_vVerticalFogStartColor,
        cb_fogs[layer].cb_vVerticalFogEndColor, saturate(vertical));
    float fade = 1.0 - saturate(viewDistance * cb_fogs[layer].cb_fVerticalFogInvFade);
    float heightWeight = (1.0 - fade * fade) * heightFog.a;

    float horizontal = FogRamp(viewDistance, cb_fogs[layer].cb_fFogStart,
        cb_fogs[layer].cb_fFogInvRange, max(0.0001, cb_fogs[layer].cb_fFogFalloff));
    float4 distanceFog = lerp(cb_fogs[layer].cb_vFogStartColor,
        cb_fogs[layer].cb_vFogEndColor, horizontal);
    float distanceWeight = distanceFog.a * saturate(viewDistance * cb_fogs[layer].cb_fFogInvFade);
    return float4(lerp(distanceFog.rgb, heightFog.rgb, heightWeight),
                  lerp(heightWeight, distanceWeight, horizontal));
}
#endif
