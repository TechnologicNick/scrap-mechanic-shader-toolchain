// Asset instances supply separate matrices for points and normals. Their
// packed fields hold paint, pose weights, cutoff, animation and dither.
struct AssetVertex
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
    float4 rowX : LTW0;
    float4 rowY : LTW1;
    float4 rowZ : LTW2;
    float3 normalX : NOR0;
    float3 normalY : NOR1;
    float3 normalZ : NOR2;
    uint3 instance : INSTANCE_DATA;
};

#if VS_WATER
float3 WaterVertex(float3 world)
{
    // Snap neighboring patches to the same quarter-unit grid and suppress
    // height motion within four units of the camera.
    float distance = length(world - cb_vMainCameraWorldPosition);
    float near = 1.0 - min(1.0, distance * 0.25);
    world = round(world * 4.0) * 0.25;
    uint2 cell = uint2(frac(world.xy / cb_fWaterMapPatchSize) * cb_uWaterMapSize);
    float height = cb_fWaterHeightScale * tHeight.Load(int3(cell, 0));
    world.z += height * (1.0 - near * near);
    return world;
}
#endif

MaterialVaryings mainVS(AssetVertex vertex)
{
    MaterialVaryings result;
    float3x4 placement = float3x4(vertex.rowX, vertex.rowY, vertex.rowZ);
    float3x3 normals = float3x3(vertex.normalX, vertex.normalY, vertex.normalZ);
    float3 origin = placement._m03_m13_m23;
    float3 position = vertex.position;
    float3 restNormal = vertex.normal * 2.0 - 1.0;
#if TRANSFER_TANGENTS
    // The tangent frame uses the rest mesh even when pose normals change.
    float3 tangent, bitangent;
    DecodeTangentFrame(vertex.tangent, restNormal, tangent, bitangent);
#endif
    float3 normal = restNormal;

    // Unpack all per-instance data before applying the pose deltas.
#if TRANSFER_COLOR
    result.color = UnpackPaint(vertex.instance.x);
#endif
#if VS_POSE_0_ANIM || VS_POSE_1_ANIM || VS_POSE_2_ANIM
    // The third weight shares the low half of Z with the cutoff field.
    uint3 poses = uint3(vertex.instance.y & 65535u, vertex.instance.y >> 16,
                        vertex.instance.z & 65535u);
    float3 weights = float3(poses) / 65535.0;
#endif
#if TRANSFER_DITHER
    result.dither = float(vertex.instance.z >> 24) / 255.0;
#endif

#if VS_POSE_0_ANIM
    position += (vertex.posePosition0 - vertex.position) * weights.x;
    normal += (vertex.poseNormal0 * 2.0 - 1.0 - restNormal) * weights.x;
#endif
#if VS_POSE_1_ANIM
    position += (vertex.posePosition1 - vertex.position) * weights.y;
    normal += (vertex.poseNormal1 * 2.0 - restNormal - 1.0) * weights.y;
#endif
#if VS_POSE_2_ANIM
    position += (vertex.posePosition2 - vertex.position) * weights.z;
    normal += (vertex.poseNormal2 * 2.0 - restNormal - 1.0) * weights.z;
#endif
#if VS_LASER_DISPLACEMENT
    float laserOffset;
    position = DisplaceLaser(position, normal, vertex.uv.y, laserOffset);
#endif
    float3 world = mul(placement, float4(position, 1));
#if VS_WIND_BASE
    world = BendAsset(world, placement, normal, vertex.color.rb);
#endif
#if VS_WATER
    world = WaterVertex(world);
#endif
    float4 view = mul(worldToView, float4(world, 1));
    result.position = mul(cb_xViewToProjection, view);
#if TRANSFER_VIEW_POSITION
    result.viewPosition = view.xyz;
#endif
#if TRANSFER_WORLD_POSITION
    result.worldPosition = world;
#endif
#if TRANSFER_TANGENTS
    float3x3 modelView = mul((float3x3)worldToView, (float3x3)placement);
#endif
#if TRANSFER_NORMAL
    float3 worldNormal = mul(normals, normal);
    result.normal = normalize(mul((float3x3)worldToView, worldNormal));
#endif
#if TRANSFER_TANGENTS
    result.tangent = normalize(mul(modelView, tangent));
    result.bitangent = normalize(mul(modelView, bitangent));
#endif
#if TRANSFER_OBJECT_TANGENT
    float3 right = normalize(placement._m00_m10_m20);
    float3 forward = normalize(placement._m01_m11_m21);
    float3 axis = lerp(forward, right, abs(dot(mul((float3x3)placement, normal), forward)));
    result.objectTangent = normalize(mul((float3x3)worldToView, axis));
#endif

#if VS_UV0_ADAPTIVE_SCALE || VS_UV1_ADAPTIVE_SCALE
    const float3 diagonal = normalize(float3(1, 1, 1));
    float scale = 4.0 * length(mul((float3x3)placement, diagonal));
#endif
#if TRANSFER_UV0
    result.uv = vertex.uv;
#if VS_UV0_ADAPTIVE_SCALE
    result.uv *= scale;
#endif
#if VS_UV_ANIM
    float frame = float((vertex.instance.z >> 16) & 255);
    float columns = ceil(1.0 / uvAnimationFrame.x);
    float column = fmod(frame, columns);
    float row = floor((frame + 0.5) / columns);
    result.uv += uvAnimationFrame.xy * float2(column, -row);
#endif
#if VS_UV0_SCROLL
    result.uv += frac(cb_uvScroll.vSpeed * cb_fTime);
#endif
#if VS_UV0_STEP
    result.uv += round(cb_uvStep.vInvDuration * cb_fTime) * cb_uvStep.vStep;
#endif
#endif
#if TRANSFER_UV1
    result.detailUv = vertex.detailUv;
#if VS_UV1_ADAPTIVE_SCALE
    result.detailUv *= scale;
#endif
#if VS_UV1_ADAPTIVE_TRANSLATION
    result.detailUv += (origin.xy - origin.z * 0.5) * 0.125;
#endif
#if VS_UV1_SCROLL
    result.detailUv += frac(cb_uvScroll.vSpeed * cb_fTime);
#endif
#if VS_UV1_STEP
    result.detailUv += round(cb_uvStep.vInvDuration * cb_fTime) * cb_uvStep.vStep;
#endif
#endif
#if TRANSFER_COLOR && VS_LASER_DISPLACEMENT
    result.color.rgb += LaserEmission(position);
#endif
#if TRANSFER_OCCLUSION
    result.occlusion = VertexOcclusion(vertex.color);
#if VS_INVERT_OCCLUSION
    result.occlusion = 1.0 - result.occlusion;
#endif
#endif
#if TRANSFER_DITHER || TRANSFER_SCREEN_UV
    // Dither at viewport resolution before scaling UVs into the frame texture.
    float3 screen = ProjectScreenUv(result.position, false);
#endif
#if TRANSFER_DITHER
    result.noiseUv = (float2(cb_vuViewportSize) * screen.xy) / 128.0;
#endif
#if TRANSFER_SCREEN_UV
    result.screen = float3(screen.xy * cb_vRenderScale, screen.z);
#endif
#if PARALLAX_PLANE
    result.planeOrigin = float4(mul(worldToView, float4(origin, 1)).xyz, 0);
#endif
#if TRANSFER_CUTOFF
    result.cutoff = float(vertex.instance.z & 65535u) / 65535.0;
#endif
#if TRANSFER_LASER_OFFSET
    result.laserOffset = laserOffset;
#endif
#if TRANSFER_LASER_MASK
    result.laserMask = vertex.color.r;
#endif
#if TRANSFER_FOG_COLOR
    float distance = length(view.xyz);
#if !VS_WATER
    // These passes broadcast the distance and take its length again.
    distance = length(distance.xxx);
#endif
    result.fog = MaterialFog(world.z, distance);
#endif
    return result;
}
