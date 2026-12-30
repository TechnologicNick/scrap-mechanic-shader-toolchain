#if PS_PERM_GBUFFER
#if PS_MATERIAL_HAIR || PS_MATERIAL_METAL
float AnisotropyAngle(MaterialVaryings input, float3 normal, float2 direction)
{
#if TRANSFER_OBJECT_TANGENT
    float3 tangent = normalize(input.objectTangent);
    float3 bitangent = normalize(cross(normal, tangent));
#else
    float3 tangent = normalize(input.tangent);
    float3 bitangent = normalize(input.bitangent);
#endif
#if PS_DIRECTIONAL_MAP
    float2 grain = normalize(tDir.Sample(LinearWrapWrap, input.uv.xy).xy * 2.0 - 1.0);
    direction = float2(dot(float2(direction.y, -direction.x), grain), dot(direction, grain));
#endif
    float3 anisotropy = normalize(tangent * direction.x + bitangent * direction.y);
    return EncodeTangentAngle(normal, anisotropy);
}
#endif

// The blue channel holds an angle, thickness or occlusion according to
// the model encoded in alpha.
float4 PackMaterial(MaterialVaryings input, MaterialSurface surface)
{
    float2 response = float2(surface.specular, surface.gloss);
#if PS_MATERIAL_METAL
    uint profile = cb_materialIndex.uIdx;
    float2 direction = cb_profiles.arrMetal[profile].vAnisotropicDirection;
    float orientation = AnisotropyAngle(input, surface.normal, direction);
    return float4(response, orientation, EncodeMaterialTag(MODEL_METAL, profile));
#elif PS_MATERIAL_HAIR
    uint profile = cb_materialIndex.uIdx;
    float2 direction = cb_profiles.arrHair[profile].vAnisotropicDirection;
    float orientation = AnisotropyAngle(input, surface.normal, direction);
    return float4(response, orientation, EncodeMaterialTag(MODEL_HAIR, profile));
#elif PS_MATERIAL_SKIN
    float thickness = tThickness.Sample(LinearWrapWrap, input.uv.xy).r;
    uint profile = vPaletteIndices.x;
    return float4(response, thickness, EncodeMaterialTag(MODEL_SKIN, profile));
#elif PS_MATERIAL_FOILAGED
    return float4(response, input.occlusion, EncodeMaterialTag(MODEL_FOLIAGE, 0u));
#elif PS_MATERIAL_TRANSLUCENT
    return float4(response, surface.thickness, EncodeMaterialTag(MODEL_TRANSLUCENT, 0u));
#elif PS_GBUFFER_BLEND
    return float4(response, 0.0, surface.coverage);
#else
    return float4(response, 0.0, EncodeMaterialTag(MODEL_DEFAULT, 0u));
#endif
}

GBuffer WriteGBuffer(MaterialVaryings input)
{
#if TRANSFER_DITHER
    if (input.dither > 0.0)
    {
        float noise = tDitherNoise.Sample(PointWrapWrap, input.noiseUv).r;
        if (noise < input.dither)
            discard;
    }
#endif
    MaterialSurface surface = ReadSurface(input);
    GBuffer output;
#if PS_GBUFFER_BLEND
    output.albedoGlow = float4(surface.albedo, surface.coverage);
#else
    output.albedoGlow = float4(surface.albedo, surface.glow);
#endif
    output.viewNormal = EncodeViewNormal(surface.normal);
    output.material = PackMaterial(input, surface);
    return output;
}
#elif SM_REFLECTION_PASS
// The reflection prepass only needs specular intensity, gloss and normal.
// The glass lookup offsets the sampled response by one. Constant parameters
// already contain their final values.
struct ReflectionSurface
{
    float4 material : SV_Target0;
    float2 viewNormal : SV_Target1;
};

ReflectionSurface WriteReflectionSurface(MaterialVaryings input)
{
#if TERRAIN_WATER
    ReflectionSurface output;
    output.material = float4(1, 1, 0, WATER_REFLECTION_TAG);
    output.viewNormal = EncodeViewNormal(WaterReflectionNormal(input));
#else
#if PS_SET_PARAMS
    float2 response = float2(cb_offset.fSpecular, cb_offset.fGloss);
#elif PS_ASG_TEX
    float4 asg = ReadAsg(input);
#if PS_ALPHA_CUTOFF
    if (asg.r < 0.5)
        discard;
#endif
    float2 response = asg.ag;
#if PS_GLASS || PS_GLASS_OPAQUE
    response += 1.0;
#endif
#else
    float2 response = 0.0;
#endif
#if TRANSFER_CUTOFF
    DissolveDistance(input);
#endif
    ReflectionSurface output;
    output.material = float4(response, 0.0, SURFACE_REFLECTION_TAG);
    output.viewNormal = EncodeViewNormal(MaterialNormal(input));
#endif
    return output;
}
#endif
