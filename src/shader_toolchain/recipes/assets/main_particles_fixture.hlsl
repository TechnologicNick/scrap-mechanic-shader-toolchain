// A single screen triangle preserves the flat technique fields. Vary depth
// across it to hit both sides of the soft-particle intersection test.
cbuffer Fixture : register(b3) { float4 probe; }

ParticleVaryings harnessVS(uint vertexId : SV_VertexID)
{
    float2 ndc = vertexId == 0 ? float2(-1, -1) :
                 vertexId == 1 ? float2(3, -1) : float2(-1, 3);
    ParticleVaryings output;
    output.position = float4(ndc, 0.5, 1);
    output.screen = ndc * float2(0.5, -0.5) + 0.5;
    output.uv = output.screen * (0.25 + 0.75 * probe.y) + 0.2 * probe.xz;
    output.depth = 0.05 + probe.z * 1.4 + output.screen.x * 0.7;
    output.techniqueId = uint(probe.x * 8.0);
    output.tint = probe.wzyx;
#if CUTOFF
    output.cutoff = probe.y;
#endif
#if NORMALS
    sincos(probe.w * 6.2831853, output.tangent.x, output.tangent.y);
#endif
#if FORWARD
    output.light = probe.xyz * 1.6;
#if NORMALS
    output.lightDirection = float3(ndc, 0.01) + 2.0 * probe.xyz - 1.0;
#endif
#endif
    return output;
}
