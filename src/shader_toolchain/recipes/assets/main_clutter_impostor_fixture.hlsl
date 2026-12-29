cbuffer Fixture : register(b3) { float4 probe; }

ClutterBillboard harnessVS(uint id : SV_VertexID)
{
    float2 ndc = id == 0 ? float2(-1, -1) : id == 1 ? float2(3, -1) : float2(-1, 3);
    ClutterBillboard output;
    output.position = float4(ndc, 0.5, 1.0);
    output.uv = ndc * 0.5 + 0.5;
    output.occlusion = output.uv.y * (probe.z + 0.5);
    output.viewNormal = float3(ndc + probe.xy - 0.5, probe.w * 2.0 - 1.0);
    output.tint = probe.yzx;
    output.layer = uint(probe.x * 6.0);
    return output;
}
