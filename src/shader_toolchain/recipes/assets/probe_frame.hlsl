static const float PROBE_PI = 3.14159265;
static const float GOLDEN_ANGLE = PROBE_PI * (3.0 - sqrt(5.0));

// Sampling and integration use Z up. Only cube lookups take Y up.
float3 ProbeTextureDirection(float3 direction)
{
#if defined(PS_OCTAHEDRAL)
    return direction;
#else
    return direction.xzy;
#endif
}

struct ProbeFrame
{
    float3 normal;
    float3 tangent;
    float3 bitangent;
};

ProbeFrame BuildHemisphereBasis(float3 normal)
{
    ProbeFrame frame;
    frame.normal = normal;
    // The sign keeps the denominator away from zero even at the poles.
    float hemisphere = normal.z >= 0.0 ? 1.0 : -1.0;
    float scale = -1.0 / (normal.z + hemisphere);
    float diagonal = normal.x * normal.y * scale;
    frame.tangent = float3(
        1.0 + hemisphere * (normal.x * normal.x) * scale,
        hemisphere * diagonal,
        -hemisphere * normal.x);
    frame.bitangent = float3(diagonal, hemisphere + normal.y * normal.y * scale, -normal.y);
    return frame;
}

float3 HemisphereDirection(ProbeFrame frame, float angle, float radial, float cosine)
{
    float sineAngle, cosineAngle;
    sincos(angle, sineAngle, cosineAngle);
    float2 azimuth = float2(cosineAngle * radial, sineAngle * radial);
    float3 local = frame.tangent * azimuth.x + frame.bitangent * azimuth.y;
    return normalize(local + frame.normal * cosine);
}
