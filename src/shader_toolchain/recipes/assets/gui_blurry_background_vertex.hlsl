// SM_BINDINGS_BEGIN
// SM_BINDINGS_END

void mainVS(
    float3 position : POSITION0,
    float4 color : COLOR0,
    float2 textureCoordinates : TEXCOORD0,
    out float4 clipPosition : SV_POSITION0,
    out float4 outputColor : TEXCOORD0,
    out float2 outputTextureCoordinates : TEXCOORD1
)
{
    clipPosition = float4(position, 1.0);
    outputColor = color;
    outputTextureCoordinates = textureCoordinates;
}
