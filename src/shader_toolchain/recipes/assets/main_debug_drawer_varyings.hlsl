struct DebugVaryings
{
    float4 position : SV_Position;
    float4 viewPosition : VIEW_POSITION0;
    noperspective centroid float3 screen : SCREEN_UV0;
    nointerpolation float4 color : TEXCOORD0;
};
