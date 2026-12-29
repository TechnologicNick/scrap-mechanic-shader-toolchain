#if PS_PERM_GBUFFER || PS_PERM_IMPOSTOR || SM_REFLECTION_PASS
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

#if PS_PERM_GBUFFER
struct GBuffer
{
    float4 albedoGlow : SV_Target0;
    float2 viewNormal : SV_Target1;
    float4 material : SV_Target2;
};
#endif
