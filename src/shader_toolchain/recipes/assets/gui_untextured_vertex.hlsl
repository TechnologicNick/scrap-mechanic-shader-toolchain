// SM_BINDINGS_BEGIN
// SM_BINDINGS_END

void mainVS_Untextured(
    float3 position : POSITION0,
    float4 color : COLOR0,
    out float4 clipPosition : SV_POSITION0,
    out float4 outputColor : TEXCOORD0
)
{
    clipPosition = float4(position, 1.0);
    outputColor = color;
}
