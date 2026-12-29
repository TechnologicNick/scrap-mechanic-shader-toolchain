struct LineVaryings
{
    float4 position : SV_Position;
    float2 uv : TEXCOORD0;
    float along : TEXCOORD1;
    nointerpolation float segmentLength : TEXCOORD2;
    nointerpolation float3 color : COLOR0;
#if TRANSFER_SCREEN_UV
    noperspective centroid float3 screen : SCREEN_UV;
#endif
#if PIXEL_SHADER && !PS_PERM_DEPTH
    uint frontFace : SV_IsFrontFace;
#endif
};
