// Characters carry the object transform as three rows. The animation palette
// is already relative to this character, so bone indices have no parent offset.
struct CharacterVertex
{
    float3 position : POSITION0;
    float2 uv : TEXCOORD0;
#if VS_INPUT_UV1
    float2 detailUv : TEXCOORD1;
#endif
    float3 normal : NORMAL0;
#if VS_INPUT_TANGENTS
    float4 tangent : TANGENT0;
#endif
#if VS_INPUT_COLOR
    float4 color : COLOR0;
#endif
#if VS_SKEL_ANIM
    uint4 indices : INDICES;
    float4 weights : WEIGHTS;
#endif
#if VS_POSE_0_ANIM
    float3 posePosition : POSITION1;
    float3 poseNormal : NORMAL1;
#endif
    float4 rowX : LTW0;
    float4 rowY : LTW1;
    float4 rowZ : LTW2;
};

MaterialVaryings mainVS(CharacterVertex vertex)
{
    MaterialVaryings result;
    float4x4 placement = float4x4(vertex.rowX, vertex.rowY, vertex.rowZ, float4(0, 0, 0, 1));
    float4x4 modelView = mul(worldToView, placement);
    float3 position = vertex.position;
    float3 restNormal = mad(vertex.normal, 2.0, -1.0);
#if TRANSFER_TANGENTS
    // Morphing changes the normal but preserves the rest tangent frame.
    float3 tangent = mad(vertex.tangent.xyz, 2.0, -1.0);
    float3 bitangent = cross(restNormal, tangent) * TangentHandedness(vertex.tangent.w);
#endif
    float3 normal = restNormal;
#if VS_POSE_0_ANIM
    float blend = cb_vInstancePoseWeights.x;
    position += (vertex.posePosition - position) * blend;
    normal += (vertex.poseNormal * 2.0 - 1.0 - normal) * blend;
#endif
#if VS_SKEL_ANIM
    position = SkinVertex(float4(position, 1.0), vertex.indices, vertex.weights);
    normal = SkinVertex(float4(normal, 0.0), vertex.indices, vertex.weights);
#if TRANSFER_TANGENTS
    tangent = SkinVertex(float4(tangent, 0.0), vertex.indices, vertex.weights);
    bitangent = SkinVertex(float4(bitangent, 0.0), vertex.indices, vertex.weights);
#endif
#endif
#if VS_WAVE
    const float3 diagonal = normalize(float3(1, 1, 1));
    float scale = length(mul((float3x3)placement, diagonal));
    position += WaveOffset(position, normal, scale);
#endif
#if VS_LASER_DISPLACEMENT
    float laserOffset;
    position = DisplaceLaser(position, normal, vertex.uv.y, laserOffset);
#endif

    float4 view = mul(modelView, float4(position, 1));
    result.position = mul(cb_xViewToProjection, view);
#if TRANSFER_VIEW_POSITION
    result.viewPosition = view.xyz;
#endif
#if PARALLAX_PLANE
    result.planeOrigin = float4(modelView._m03_m13_m23, 0);
#endif
#if TRANSFER_NORMAL
    result.normal = normalize(mul((float3x3)modelView, normal));
#endif
#if TRANSFER_TANGENTS
    result.tangent = normalize(mul((float3x3)modelView, tangent));
    result.bitangent = normalize(mul((float3x3)modelView, bitangent));
#endif
#if TRANSFER_OBJECT_TANGENT
    float3 right = normalize(placement._m00_m10_m20);
    float3 forward = normalize(placement._m01_m11_m21);
    float3 worldNormal = normalize(mul((float3x3)placement, normal));
    float3 axis = lerp(forward, right, abs(dot(worldNormal, forward)));
    result.objectTangent = normalize(mul((float3x3)worldToView, axis));
#endif
#if TRANSFER_UV0
    result.uv = vertex.uv;
#if VS_UV0_SCROLL
    result.uv += frac(cb_uvScroll.vSpeed * cb_fTime);
#endif
#if VS_UV0_STEP
    result.uv += round(cb_uvStep.vInvDuration * cb_fTime) * cb_uvStep.vStep;
#endif
#endif
#if TRANSFER_UV1
    result.detailUv = vertex.detailUv;
#endif
#if TRANSFER_OCCLUSION
#if VS_OCCLUSION_CHANNEL_R
    result.occlusion = vertex.color.r;
#else
    result.occlusion = 1.0;
#endif
#endif
#if TRANSFER_COLOR
    result.color = cb_vObjectColor;
#if VS_LASER_DISPLACEMENT
    result.color.rgb += LaserEmission(position);
#endif
#endif
#if TRANSFER_LASER_OFFSET
    result.laserOffset = laserOffset;
#endif
#if TRANSFER_SCREEN_UV
    result.screen = ProjectScreenUv(result.position);
#endif
#if TRANSFER_FOG_COLOR
    float height = dot(vertex.rowZ, float4(position, 1.0));
    result.fog = MaterialFog(height, length(view.xyz));
#endif
    return result;
}
