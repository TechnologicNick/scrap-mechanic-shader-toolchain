#if (PS_PERM_GBUFFER && (PS_MATERIAL_HAIR || PS_MATERIAL_METAL)) || SM_VOXEL_TERRAIN
// Store a direction as a turn in the local frame of the packed normal.
float EncodeTangentAngle(float3 normal, float3 direction)
{
    float3 up = abs(normal.y) > 0.99 ? float3(1, 0, 0) : float3(0, 1, 0);
    float3 axisX = normalize(cross(normal, up));
    float3 axisY = cross(normal, axisX);
    float angle = atan2(dot(direction, axisY), dot(direction, axisX));
    const float turn = 6.28318548;
    return (angle < 0.0 ? angle + turn : angle) / turn;
}
#endif

#if PS_PERM_GBUFFER || PS_PERM_IMPOSTOR || SM_REFLECTION_PASS || SM_VOXEL_TERRAIN
float2 EncodeViewNormal(float3 normal)
{
    float3 oct = normal / (abs(normal.x) + abs(normal.y) + abs(normal.z));
    // FXC carries this component order back into the normal's dot products.
#if (SM_REFLECTION_PASS || PS_PERM_IMPOSTOR) && TRANSFER_CUTOFF
    bool3 positive = oct >= 0.0;
#else
    bool3 positive = (oct.zxy >= 0.0).yzx;
#endif
    float2 signs = positive.xy ? 1.0 : -1.0;
    float2 folded = (1.0 - abs(oct.yx)) * signs;
    return (positive.z ? oct.xy : folded) * 0.5 + 0.5;
}
#endif

#if PS_PERM_GBUFFER || SM_VOXEL_TERRAIN
struct GBuffer
{
    float4 albedoGlow : SV_Target0;
    float2 viewNormal : SV_Target1;
    float4 material : SV_Target2;
#if SM_VOXEL_TERRAIN && PARALLAX
    float parallaxDepth : SV_Target3;
#endif
};
#endif
