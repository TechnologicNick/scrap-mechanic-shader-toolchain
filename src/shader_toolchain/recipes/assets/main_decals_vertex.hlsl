DecalVaryings mainVS(float4 position : POSITION0, uint instanceId : SV_InstanceID0)
{
    DecalVaryings output;
    uint decalIndex = instanceId + cb_uDecalOffset;
    float3 viewPosition = float3(
        dot(cb_arrDecals[decalIndex].Row0, position),
        dot(cb_arrDecals[decalIndex].Row1, position),
        dot(cb_arrDecals[decalIndex].Row2, position));
    output.position = mul(cb_xViewToProjection, float4(viewPosition, position.w));
    output.screenUv = output.position.xy / output.position.w
        * float2(0.5, -0.5) + 0.5;
    output.decalIndex = decalIndex;
    return output;
}
