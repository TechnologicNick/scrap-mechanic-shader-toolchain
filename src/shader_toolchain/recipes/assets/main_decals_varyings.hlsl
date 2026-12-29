struct DecalVaryings
{
    float4 position : SV_Position;
    noperspective centroid float2 screenUv : TEXCOORD0;
    nointerpolation uint decalIndex : INDEX0;
};
