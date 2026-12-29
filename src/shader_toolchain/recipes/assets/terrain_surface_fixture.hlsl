cbuffer Fixture : register(b3) { float4 probe; }

TerrainSurface harnessVS(uint id : SV_VertexID)
{
    float2 ndc = id == 0 ? float2(-1, -1) : id == 1 ? float2(3, -1) : float2(-1, 3);
    TerrainSurface output;
    output.position = float4(ndc, 0.5, 1);
    output.weightUv = ndc * 0.5 + 0.5;
    output.worldUv = ndc * (0.25 + 2.0 * probe.y) + probe.zw;
#if SM_EDITOR_TERRAIN_SURFACE
    output.color = probe;
#else
    output.color = probe.rgb;
    output.tile = uint(probe.z * 6.0);
#endif
    float2 slope = ndc * 0.5 + probe.yz - 0.5;
    output.normal = normalize(float3(slope, 1));
    output.tangent = cross(float3(0, 1, 0), output.normal);
    output.bitangent = cross(output.normal, output.tangent);
    return output;
}
