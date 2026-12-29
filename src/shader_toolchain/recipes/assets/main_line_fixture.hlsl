cbuffer Fixture : register(b3) { float4 probe; }

LineVaryings harnessVS(uint id : SV_VertexID)
{
    float2 ndc = id == 0 ? float2(-1, -1) : id == 1 ? float2(3, -1) : float2(-1, 3);
    float2 uv = ndc * float2(0.5, -0.5) + 0.5;
    float depth = probe.w * 0.98 + 0.01;
    LineVaryings output;
    output.position = float4(ndc, depth, 1.0);
    output.uv = float2(uv.x * (probe.y + 0.5), uv.y);
    output.along = uv.x;
    output.segmentLength = probe.x * 2.0;
    output.color = probe.zyw;
#if TRANSFER_SCREEN_UV
    output.screen = float3(uv, depth);
#endif
    return output;
}
