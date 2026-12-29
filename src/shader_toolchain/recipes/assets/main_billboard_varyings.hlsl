struct BillboardVaryings
{
    float4 position : SV_Position0;
    float3 texcoord : TEXCOORD0;
    float alphaScale : TEXCOORD1;
    nointerpolation uint packedColor : COLOR0;
    float depthOffset : TEXCOORD2;
    float minimumSize : TEXCOORD3;
    float3 viewPosition : VIEW_POSITION0;
#if PIXEL_SHADER
    uint frontFace : SV_IsFrontFace;
#endif
};
