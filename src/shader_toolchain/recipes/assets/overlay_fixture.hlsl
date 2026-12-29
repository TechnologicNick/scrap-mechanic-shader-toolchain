cbuffer Fixture : register(b3)
{
    float4 probe;
    float4 tint;
}

#if SM_TEXT
TextVaryings harnessVS(uint id : SV_VertexID)
#elif SM_BILLBOARD
BillboardVaryings harnessVS(uint id : SV_VertexID)
#elif SM_DEBUG_DRAWER
DebugVaryings harnessVS(uint id : SV_VertexID)
#endif
{
    float2 ndc = id == 0 ? float2(-1, -1) : id == 1 ? float2(3, -1) : float2(-1, 3);
    float2 uv = ndc * float2(0.5, -0.5) + 0.5;
    float3 viewPosition = float3(ndc, -probe.z * 120.0);
#if SM_TEXT
    TextVaryings output;
    output.uv = uv;
    output.normal = normalize(float3(ndc.xy, 2.0 * probe.y - 1.0));
    output.color = tint;
    output.instanceAsg = probe.xyz;
    output.viewPosition = viewPosition;
#elif SM_BILLBOARD
    BillboardVaryings output;
    output.texcoord = float3(uv, floor(probe.x * 6.0));
    output.alphaScale = probe.y;
    uint4 bytes = (uint4)(tint * 255.0);
    output.packedColor = bytes.x | (bytes.y << 8) | (bytes.z << 16) | (bytes.w << 24);
    output.depthOffset = probe.z;
    output.minimumSize = probe.x;
    output.viewPosition = viewPosition;
#elif SM_DEBUG_DRAWER
    DebugVaryings output;
    output.viewPosition = float4(viewPosition, 1.0);
    output.screen = float3(uv, probe.w);
    output.color = tint;
#endif
    output.position = float4(ndc, probe.w, 1.0);
    return output;
}
