// Part vertices carry either three affine rows or a compact grid placement.
struct PartVertex
{
    float3 position : POSITION0;
    float2 uv : TEXCOORD0;
#if VS_INPUT_UV1
    float2 detailUv : TEXCOORD1;
#endif
#if VS_INPUT_COLOR
    float4 color : COLOR0;
#endif
    float3 normal : NORMAL0;
#if VS_INPUT_TANGENTS
    float4 tangent : TANGENT0;
#endif
#if VS_POSE_0_ANIM
    float3 posePosition0 : POSITION1;
    float3 poseNormal0 : NORMAL1;
#endif
#if VS_POSE_1_ANIM
    float3 posePosition1 : POSITION2;
    float3 poseNormal1 : NORMAL2;
#endif
#if VS_POSE_2_ANIM
    float3 posePosition2 : POSITION3;
    float3 poseNormal2 : NORMAL3;
#endif
#if VS_SKEL_ANIM
    uint4 indices : INDICES;
    float4 weights : WEIGHTS;
#endif
#if VS_FULL_TRANSFORM
    float4 rowX : LTW0;
    float4 rowY : LTW1;
    float4 rowZ : LTW2;
#else
    int4 grid : LTWPACKED;
#endif
    // X is packed RGBA. Y holds the parent (bits 0-9), accent (10-15),
    // bone offset (16-25) and shake weight (26-31). The texture-array
    // permutation reads bits 16-29 as a single layer index instead.
    // Z and W are reused for pose weights, UV animation and dissolve.
    uint4 instance : INSTANCE_DATA;
};

#if VS_WAVE
float PartScale(float4x4 placement)
{
    const float3 diagonal = normalize(float3(1, 1, 1));
    return length(mul(placement, float4(diagonal, 0)));
}
#endif

#if TRANSFER_UV0 && (VS_UV0_PLANAR_WORLD_SPACE || VS_UV0_ADAPTIVE_SCALE || VS_UV_ANIM || VS_UV0_SCROLL || VS_UV0_STEP)
#define SM_TRANSFORM_UV 1
float2 PartUv(PartVertex vertex, float4x4 placement, float3 worldPosition, float3 normal)
{
#if VS_UV0_PLANAR_WORLD_SPACE
    float3 worldNormal = mul((float3x3)placement, normal);
    // Tilt the reference axis away from vertical on horizontal surfaces.
    const float3 down = float3(0, 0, -1);
    float slope = abs(dot(worldNormal, down));
    float3 axis = lerp(down, float3(0, 1, 0), slope);
    float3 u = normalize(cross(worldNormal, axis));
    float3 v = normalize(cross(worldNormal, u));
    return float2(dot(worldPosition, u), dot(worldPosition, v)) * cb_planarWorldSpace.vScale;
#else
    float2 uv = vertex.uv;
#if VS_UV0_ADAPTIVE_SCALE
    const float3 diagonal = normalize(float3(1, 1, 1));
    uv *= 4.0 * length(mul((float3x3)placement, diagonal));
#endif
#if VS_UV_ANIM
    uv += AnimationOffset(float((vertex.instance.w >> 16) & 65535u));
#endif
#if VS_UV0_SCROLL
    uv += frac(cb_uvScroll.vSpeed * cb_fTime);
#endif
#if VS_UV0_STEP
    uv += round(cb_uvStep.vInvDuration * cb_fTime) * cb_uvStep.vStep;
#endif
    return uv;
#endif
}
#endif

#if TRANSFER_OBJECT_TANGENT
float3 ObjectTangent(float4x4 placement, float3 worldNormal)
{
    float3 right = normalize(mul((float3x3)placement, float3(1.0, 0.0, 0.0)));
    float3 forward = normalize(mul((float3x3)placement, float3(0.0, 1.0, 0.0)));
    float alignment = abs(dot(worldNormal, forward));
    float3 direction = lerp(forward, right, alignment);
    return normalize(mul((float3x3)worldToView, direction));
}
#endif

MaterialVaryings mainVS(PartVertex vertex)
{
    MaterialVaryings result;
    static const float4 bottom = float4(0.0, 0.0, 0.0, 1.0);
#if VS_FULL_TRANSFORM
    float4x4 placement = float4x4(vertex.rowX, vertex.rowY, vertex.rowZ, bottom);
#else
    // Each orientation nibble selects one of six quarter-unit axes.
    static const float3 axes[6] = {
        float3(0.0, 0.0, -0.25), float3(0.0, -0.25, 0.0), float3(-0.25, 0.0, 0.0),
        float3(0.25, 0.0, 0.0), float3(0.0, 0.25, 0.0), float3(0.0, 0.0, 0.25)
    };
    float3 right = axes[vertex.grid.w & 15u];
    float3 up = axes[(vertex.grid.w >> 4u) & 15u];
    float3 forward = normalize(cross(up, right)) * 0.25;
    float3 gridOrigin = float3(vertex.grid.xyz) * 0.125;
    float4x4 placement = float4x4(
        right.x, forward.x, up.x, gridOrigin.x,
        right.y, forward.y, up.y, gridOrigin.y,
        right.z, forward.z, up.z, gridOrigin.z,
        bottom);
#endif

#if TRANSFER_COLOR && !VS_PICKING_BUFFER
    result.color = UnpackPaint(vertex.instance.x);
#endif
#if !VS_FULL_TRANSFORM || VS_TRANSFORM_BUFFER || VS_PICKING_BUFFER
    uint parent = vertex.instance.y & 1023u;
#endif
#if VS_SKIP_OPTIMIZATION
    // The unoptimized skinning path extracts the high half before masking.
    uint upper = (vertex.instance.y >> 16u) & 65535u;
    uint meshIndex = upper & 16383u;
    float shakeWeight = float(upper >> 10u) * (1.0 / 63.0);
#else
    float shakeWeight = float(vertex.instance.y >> 26) * (1.0 / 63.0);
#endif
#if !VS_FULL_TRANSFORM || VS_TRANSFORM_BUFFER
    placement = mul(transformArray[parent], placement);
#endif
#if VS_POSE_0_ANIM || TRANSFER_CUTOFF
    // The low half of W doubles as the third pose weight and dissolve cutoff.
    float3 weights = float3(vertex.instance.z & 65535u, vertex.instance.z >> 16, vertex.instance.w & 65535u)
                   * (1.0 / 65535.0);
#endif
    float3 position = vertex.position;
    float3 restNormal = mad(vertex.normal, 2.0, -1.0);
#if VS_WAVE
    position += WaveOffset(position, restNormal, PartScale(placement));
#elif VS_WAVE_NO_SCALE
    position += WaveOffset(position, restNormal, 0.25);
#endif

#if TRANSFER_TANGENTS
    // The tangent frame belongs to the rest mesh, before the normal morphs.
    float3 tangent = mad(vertex.tangent.xyz, 2.0, -1.0);
    float3 bitangent = cross(restNormal, tangent) * TangentHandedness(vertex.tangent.w);
#endif
    float3 normal = restNormal;

#if VS_POSE_0_ANIM
    // Each morph target stores the whole pose. All deltas use the rest pose.
    position += (vertex.posePosition0 - vertex.position) * weights.x;
    normal += (vertex.poseNormal0 * 2.0 - 1.0 - restNormal) * weights.x;
#if VS_POSE_1_ANIM
    position += (vertex.posePosition1 - vertex.position) * weights.y;
    normal += (vertex.poseNormal1 * 2.0 - 1.0 - restNormal) * weights.y;
#endif
#if VS_POSE_2_ANIM
    position += (vertex.posePosition2 - vertex.position) * weights.z;
    normal += (vertex.poseNormal2 * 2.0 - 1.0 - restNormal) * weights.z;
#endif
#endif
#if VS_LASER_DISPLACEMENT
    float laserOffset;
    position = DisplaceLaser(position, normal, vertex.uv.y, laserOffset);
#endif
#if VS_SKEL_ANIM && VS_SKIP_OPTIMIZATION
    // One matrix fetch per bone feeds the position and the entire tangent frame.
    // The unoptimized program accumulates four explicit MADs starting at zero.
    uint boneBase = meshIndex & 1023u;
    float3 skinnedPosition = 0.0;
    float3 skinnedNormal = 0.0;
#if TRANSFER_TANGENTS
    float4 normalZxy = float4(normal.zxy, 0.0);
    float3 skinnedTangent = 0.0;
    float3 skinnedBitangent = 0.0;
#endif
    [unroll] for (uint i = 0; i < 4; ++i)
    {
        float3x4 bone = (float3x4)xBones[boneBase + vertex.indices[i]];
        float weight = vertex.weights[i];
        skinnedPosition = mad(mul(bone, float4(position, 1.0)), weight, skinnedPosition);
#if TRANSFER_TANGENTS
        // The normal dots retain the cross product's ZXY order. Reordering
        // both sides of a dot can change the rounding of its partial sums.
        float3 posed = float3(dot(bone[0].zxyw, normalZxy), dot(bone[1].zxyw, normalZxy),
                              dot(bone[2].zxyw, normalZxy));
        skinnedNormal = mad(posed, weight, skinnedNormal);
        skinnedTangent = mad(mul(bone, float4(tangent, 0.0)), weight, skinnedTangent);
        skinnedBitangent = mad(mul(bone, float4(bitangent, 0.0)), weight, skinnedBitangent);
#else
        skinnedNormal = mad(mul(bone, float4(normal, 0.0)), weight, skinnedNormal);
#endif
    }
    position = skinnedPosition;
    normal = skinnedNormal;
#if TRANSFER_TANGENTS
    tangent = skinnedTangent;
    bitangent = skinnedBitangent;
#endif
#elif VS_SKEL_ANIM
    uint boneBase = (vertex.instance.y >> 16) & 1023u;
    uint4 bones = vertex.indices + boneBase;
    position = SkinVertex(float4(position, 1.0), bones, vertex.weights);
    normal = SkinVertex(float4(normal, 0.0), bones, vertex.weights);
#if TRANSFER_TANGENTS
    tangent = SkinVertex(float4(tangent, 0.0), bones, vertex.weights);
    bitangent = SkinVertex(float4(bitangent, 0.0), bones, vertex.weights);
#endif
#endif

#if TRANSFER_NORMAL
    float3x3 viewBasis = (float3x3)mul(worldToView, placement);
#endif
    float3 worldPosition = mul(placement, float4(position, 1.0)).xyz + cb_vShake * shakeWeight;
    float4 viewPosition = mul(worldToView, float4(worldPosition, 1.0));
    result.position = mul(cb_xViewToProjection, viewPosition);
#if TRANSFER_VIEW_POSITION
    result.viewPosition = viewPosition.xyz;
#endif
#if TRANSFER_WORLD_POSITION
    result.worldPosition = worldPosition;
#endif

#if TRANSFER_OBJECT_TANGENT
    float3 worldNormal = mul((float3x3)placement, normal);
#endif
#if TRANSFER_NORMAL
    result.normal = normalize(mul(viewBasis, normal));
#if TRANSFER_TANGENTS
    result.tangent = normalize(mul(viewBasis, tangent));
    result.bitangent = normalize(mul(viewBasis, bitangent));
#endif
#endif
#if TRANSFER_SCREEN_UV
    result.screen = ProjectScreenUv(result.position);
#endif
#if TRANSFER_OBJECT_TANGENT
    result.objectTangent = ObjectTangent(placement, worldNormal);
#endif
#if PARALLAX_PLANE || DISCARD_BEHIND_CENTER
    float3 origin = float3(placement[0].w, placement[1].w, placement[2].w);
    result.planeOrigin = float4(mul(worldToView, float4(origin, 1.0)).xyz, 0.0);
#endif

#if TRANSFER_UV0
#if SM_TRANSFORM_UV
    result.uv.xy = PartUv(vertex, placement, worldPosition, normal);
#else
    result.uv.xy = vertex.uv;
#endif
#if INDEX_IN_UV0
    result.uv.z = float((vertex.instance.y >> 16) & 16383u);
#endif
#endif
#if TRANSFER_UV1
    result.detailUv = vertex.detailUv;
#endif
#if TRANSFER_OCCLUSION
#if VS_OCCLUSION_CHANNEL_G
    result.occlusion = vertex.color.g;
#else
    result.occlusion = vertex.color.r;
#endif
#if VS_INVERT_OCCLUSION
    result.occlusion = 1.0 - result.occlusion;
#endif
#endif
#if TRANSFER_COLOR && VS_PICKING_BUFFER
    result.color = PickingColor(parent);
#endif
#if TRANSFER_COLOR && VS_LASER_DISPLACEMENT
    result.color.rgb += LaserEmission(position);
#endif
#if TRANSFER_ACCENT_COLOR
    uint paint = (vertex.instance.y >> 10) & 63u;
    result.accentColor = cb_arrPaintPalette[paint / 4][paint % 4];
#endif
#if TRANSFER_CUTOFF
    result.cutoff = weights.z;
#endif
#if TRANSFER_LASER_MASK
    result.laserMask = vertex.color.r;
#endif
#if TRANSFER_LASER_OFFSET
#if VS_LASER_DISPLACEMENT
    result.laserOffset = laserOffset;
#else
    result.laserOffset = 0.0;
#endif
#endif
#if TRANSFER_FOG_COLOR
    result.fog = MaterialFog(worldPosition.z, length(viewPosition.xyz));
#endif
    return result;
}
