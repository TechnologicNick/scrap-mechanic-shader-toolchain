GBuffer mainPS(TerrainVaryings input)
{
    TerrainProjection p = ProjectTerrain(input);
    TerrainBlend result = (TerrainBlend)0;
#if MAX_MATERIAL_COUNT == 1
    BlendSurface(input.surface, 1.0, p, result);
#else
    BlendPalette(input, p, result);
#endif

    float scale = rcp(result.weight + 0.00001);
    float3 albedo = result.albedo * scale;
    float3 normal = result.normal * scale;
    float3 material = result.material * scale;
#if PARALLAX
    float displacement = result.displacement / result.coverage;
#endif

    GBuffer output;
    output.albedoGlow = float4(albedo * (1.0 + min(p.edge, 0.25) * 0.3), material.y);
    float2 slope = abs(normal.z) * float2(1, -1) + float2(0, 1);
    float3 grain = normalize(mul((float3x3)worldToView, float3(slope.x, 0, slope.y)));
    float3 viewNormal = mul((float3x3)worldToView, normalize(normal));
    float angle = EncodeTangentAngle(viewNormal, grain);
#if PARALLAX
    float depth = displacement - input.view.z;
    output.parallaxDepth = sqrt(saturate((depth - 0.1) / 99.9));
#endif
    output.viewNormal = EncodeViewNormal(viewNormal);
    output.material = float4(material.zx, angle, EncodeMaterialTag(MODEL_VOXEL_TERRAIN, 0u));
    return output;
}
