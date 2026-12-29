struct ClutterBillboard
{
    float4 position : SV_Position;
    float occlusion : TEXCOORD0;
    float3 viewNormal : TEXCOORD1;
    float2 uv : TEXCOORD2;
    nointerpolation float3 tint : TEXCOORD3;
    nointerpolation uint layer : TEXCOORD4;
};
