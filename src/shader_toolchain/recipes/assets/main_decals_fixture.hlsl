cbuffer Fixture : register(b3) { float4 probe; }

DecalVaryings harnessVS(uint id : SV_VertexID)
{
    float2 ndc = id == 0 ? float2(-1, -1) : id == 1 ? float2(3, -1) : float2(-1, 3);
    DecalVaryings output;
    output.position = float4(ndc, probe.y, 1.0);
    output.screenUv = ndc * float2(0.5, -0.5) + 0.5;
    output.decalIndex = (uint)(probe.x * 512.0);
    return output;
}
