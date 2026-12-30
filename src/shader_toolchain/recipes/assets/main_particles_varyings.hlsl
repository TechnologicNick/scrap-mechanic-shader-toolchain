// Technique, cutoff and tangent fit in one flat register in every permutation.
struct ParticleVaryings
{
    float4 position : SV_POSITION;
    noperspective centroid float2 screen : TEXCOORD1;
    float2 uv : TEXCOORD2;
    float depth : LINEAR_DEPTH;
    nointerpolation uint techniqueId : PS_TECH_INDEX;
#if CUTOFF
    nointerpolation float cutoff : TEXCOORD4;
#endif
#if NORMALS
    nointerpolation float2 tangent : TANGENT;
#endif
    nointerpolation float4 tint : COLOR;
#if FORWARD
    float3 light : LIGHT;
#if NORMALS
    float3 lightDirection : LIGHT_DIR;
#endif
#endif
};
