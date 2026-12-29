cbuffer Fixture : register(b3) { float4 probe; }

ImpostorVaryings harnessVS(uint id : SV_VertexID)
{
    float2 ndc = id == 0 ? float2(-1, -1) : id == 1 ? float2(3, -1) : float2(-1, 3);
    float2 uv = ndc * 0.5 + 0.5;
    float tile = floor(probe.w * 36.0);
    ImpostorVaryings output;
    output.position = float4(ndc, 0.5, 1.0);
    output.layer = floor(probe.z * 6.0);
#if DEPTH
    output.uv = ImpostorAtlasUv(uv, tile);
#else
    output.uv = uv;
    output.ditherUv = uv * 1.5 + probe.xw;
    output.rotation = (probe.z - 0.5) * 6.2831853;
    output.tiles = fmod(tile + float4(0, 1, 7, 8), 36.0);
    output.weights = probe.xyz * 2.0 - 1.0;
    uint4 rgba = uint4(probe.zwyx * 255);
    output.paint = (rgba.r << 24) | (rgba.g << 16) | (rgba.b << 8) | rgba.a;
#endif
    return output;
}
