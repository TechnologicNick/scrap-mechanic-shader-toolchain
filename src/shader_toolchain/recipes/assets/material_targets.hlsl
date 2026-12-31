#if (PS_PERM_GBUFFER && (PS_MATERIAL_HAIR || PS_MATERIAL_METAL)) || SM_VOXEL_TERRAIN
// Store a direction as a turn in the local frame of the packed normal.
float EncodeTangentAngle(float3 normal, float3 direction)
{
    float3 up = abs(normal.y) > 0.99 ? float3(1, 0, 0) : float3(0, 1, 0);
    float3 axisX = normalize(cross(normal, up));
    float3 axisY = cross(normal, axisX);
    float2 projection = float2(dot(direction, axisX), dot(direction, axisY));
    float angle = atan2(projection.y, projection.x);
    const float turn = 6.28318548;
    return (angle < 0.0 ? angle + turn : angle) / turn;
}
#endif

float2 EncodeViewNormal(float3 normal)
{
    float3 oct = normal / (abs(normal.x) + abs(normal.y) + abs(normal.z));
    // Folding the lower hemisphere before testing Z in cutout passes
    // preserves the component order of the preceding normalization dot.
#if (SM_REFLECTION_PASS || PS_PERM_IMPOSTOR) && TRANSFER_CUTOFF
    float2 signs = oct.xy >= 0.0 ? 1.0 : -1.0;
    float2 folded = (1.0 - abs(oct.yx)) * signs;
    bool upper = oct.z >= 0.0;
#else
    bool upper = oct.z >= 0.0;
    float2 folded = (1.0 - abs(oct.yx)) * (oct.xy >= 0.0 ? 1.0 : -1.0);
#endif
    return (upper ? oct.xy : folded) * 0.5 + 0.5;
}

struct GBuffer
{
    float4 albedoGlow : SV_Target0;
    float2 viewNormal : SV_Target1;
    float4 material : SV_Target2;
#if SM_VOXEL_TERRAIN && PARALLAX
    float parallaxDepth : SV_Target3;
#endif
};
