DebugVaryings mainVS(
    float3 position : POSITION0,
#if VS_MESH
    float4 localToWorld0 : LTW0,
    float4 localToWorld1 : LTW1,
    float4 localToWorld2 : LTW2,
#endif
    float4 color : COLOR0)
{
    float4 worldPosition = float4(position, 1.0);
#if VS_MESH
    float3x4 localToWorld = float3x4(localToWorld0, localToWorld1, localToWorld2);
    worldPosition.xyz = mul(localToWorld, worldPosition);
#endif

    DebugVaryings output;
    output.position = mul(worldToViewProjection, worldPosition);
    output.viewPosition = mul(worldToView, worldPosition);
    float3 ndc = output.position.xyz / output.position.w;
    output.screen = ndc * float3(0.5, -0.5, 1.0) + float3(0.5, 0.5, 0.0);
    output.screen.xy *= cb_vRenderScale;
    output.color = color.wzyx;
    return output;
}
