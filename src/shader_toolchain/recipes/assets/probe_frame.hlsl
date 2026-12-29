// Both probe formats unfold the same octahedron. Cube samples use Y as
// the vertical axis. Octahedral source textures keep it in Z.
float3 DecodeProbeDirection(float2 uv)
{
    float2 xy = uv * 2.0 - 1.0;
    float height = 1.0 - abs(xy.x) - abs(xy.y);
    float fold = saturate(-height);
    xy += xy >= 0.0 ? -fold : fold;
#if defined(PS_OCTAHEDRAL)
    return normalize(float3(xy, height));
#else
    return normalize(float3(xy.x, height, xy.y));
#endif
}

// Choose the hemisphere sign to keep the denominator away from zero.
void BuildHemisphereBasis(float3 normal, out float3 tangent, out float3 bitangent)
{
#if defined(PS_OCTAHEDRAL)
    normal = normal.xzy;
#endif
    float hemisphere = normal.y >= 0.0 ? 1.0 : -1.0;
    float scale = -1.0 / (normal.y + hemisphere);
    float diagonal = normal.x * normal.z * scale;
    tangent = float3(
        1.0 + hemisphere * (normal.x * normal.x) * scale,
        -hemisphere * normal.x,
        hemisphere * diagonal);
    bitangent = float3(diagonal, -normal.z, hemisphere + normal.z * normal.z * scale);
#if defined(PS_OCTAHEDRAL)
    tangent = tangent.xzy;
    bitangent = bitangent.xzy;
#endif
}
