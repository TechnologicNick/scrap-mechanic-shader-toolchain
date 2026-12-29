struct TextVaryings
{
    float4 position : SV_Position0;
#if defined(TRANSFER_COLOR)
    float3 viewPosition : VIEW_POSITION0;
    float2 uv : UV0;
    float3 normal : NORMAL0;
    float4 color : VERTEXCOLOR0;
    nointerpolation float3 instanceAsg : INSTANCE_ASG0;
#else
    float2 uv : UV0;
#endif
#if PIXEL_SHADER
    uint frontFace : SV_IsFrontFace;
#endif
};
