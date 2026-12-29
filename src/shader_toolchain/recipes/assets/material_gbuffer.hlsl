#if PS_PERM_GBUFFER || PS_PERM_TRANSPARANT_SURFACE_REFLECTION
float2 EncodeViewNormal(float3 normal)
{
    float3 oct = normal / (abs(normal.x) + abs(normal.y) + abs(normal.z));
    bool upperHemisphere = oct.z >= 0.0;
    float2 signs = oct.xy >= 0.0 ? 1.0 : -1.0;
    float2 folded = (1.0 - abs(oct.yx)) * signs;
    return (upperHemisphere ? oct.xy : folded) * 0.5 + 0.5;
}
#endif

#if PS_PERM_GBUFFER
struct GBuffer
{
    float4 albedoGlow : SV_Target0;
    float2 viewNormal : SV_Target1;
    float4 material : SV_Target2;
};

#if PS_MATERIAL_HAIR || PS_MATERIAL_METAL
// Store the direction as a turn in the local frame of the packed normal.
float AnisotropyAngle(MaterialVaryings input, float3 normal, float2 direction)
{
    float3 up = abs(normal.y) > 0.99 ? float3(1, 0, 0) : float3(0, 1, 0);
    float3 axisX = normalize(cross(normal, up));
    float3 axisY = cross(normal, axisX);
#if TRANSFER_OBJECT_TANGENT
    float3 tangent = normalize(input.objectTangent);
    float3 bitangent = normalize(cross(normal, tangent));
#else
    float3 tangent = normalize(input.tangent);
    float3 bitangent = normalize(input.bitangent);
#endif
#if PS_DIRECTIONAL_MAP
    float2 grain = normalize(tDir.Sample(LinearWrapWrap_s, input.uv.xy).xy * 2.0 - 1.0);
    direction = float2(dot(float2(direction.y, -direction.x), grain), dot(direction, grain));
#endif
    float3 anisotropy = normalize(tangent * direction.x + bitangent * direction.y);
    float angle = atan2(dot(anisotropy, axisY), dot(anisotropy, axisX));
    const float turn = 6.28318548;
    return (angle < 0.0 ? angle + turn : angle) / turn;
}
#endif

// The low three bits select a material model. Five high bits select a
// per-frame profile. The blue channel has a model-specific interpretation.
float4 PackMaterial(MaterialVaryings input, MaterialSurface surface)
{
    float2 response = float2(surface.specular, surface.gloss);
#if PS_MATERIAL_METAL
    uint profile = cb_materialIndex.uIdx;
    float2 direction = cb_profiles.arrMetal[profile].vAnisotropicDirection;
    float orientation = AnisotropyAngle(input, surface.normal, direction);
    return float4(response, orientation, float(((profile & 31u) << 3) | 6u) / 255.0);
#elif PS_MATERIAL_HAIR
    uint profile = cb_materialIndex.uIdx;
    float2 direction = cb_profiles.arrHair[profile].vAnisotropicDirection;
    float orientation = AnisotropyAngle(input, surface.normal, direction);
    return float4(response, orientation, float(((profile & 31u) << 3) | 4u) / 255.0);
#elif PS_MATERIAL_FOILAGED
    return float4(response, input.occlusion, 1.0 / 255.0);
#elif PS_MATERIAL_TRANSLUCENT
    return float4(response, surface.thickness, 5.0 / 255.0);
#elif PS_GBUFFER_BLEND
    return float4(response, 0.0, surface.coverage);
#else
    return float4(response, 0.0, 0.0);
#endif
}

GBuffer commonPS(MaterialVaryings input)
{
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
#endif
