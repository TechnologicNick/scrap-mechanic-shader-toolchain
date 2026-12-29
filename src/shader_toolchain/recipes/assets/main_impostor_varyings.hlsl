struct ImpostorVaryings
{
    float4 position : SV_Position;
    float2 uv : TEXCOORD0;
    nointerpolation float layer : TEXCOORD1;
#if GBUFFER
    noperspective centroid float2 ditherUv : TEXCOORD2;
    nointerpolation float rotation : TEXCOORD3;
    nointerpolation float4 tiles : TEXCOORD4;
    nointerpolation float3 weights : TEXCOORD5;
    nointerpolation uint paint : TEXCOORD6;
#endif
};

float2 ImpostorAtlasUv(float2 uv, float tile)
{
    float2 local = uv / 6.0;
    float row = tile / 6.0;
    return float2(fmod(tile, 6.0), floor(row)) / 6.0 + local;
}
