#if PS_PERM_DEPTH
void commonPS(MaterialVaryings input)
{
    TestCoverage(input);
#if TRANSFER_CUTOFF
    DissolveDistance(input);
#endif
}
#elif PS_PERM_PICKING
float4 commonPS(MaterialVaryings input) : SV_Target0
{
    TestCoverage(input);
    return input.color;
}
#elif PS_PERM_WIREFRAME
float4 commonPS(MaterialVaryings input) : SV_Target0
{
    return float4(1, 1, 1, 0.26);
}
#elif PS_PERM_OVERLAY
float4 commonPS(MaterialVaryings input) : SV_Target0
{
#if DISCARD_BEHIND_CENTER
    if (input.viewPosition.z < input.planeOrigin.z)
        discard;
#endif
#if PS_CONNECT_OVERLAY
    float2 screen = input.position.xy / float2(cb_vuViewportSize);
    float depth = tDepth.SampleLevel(LinearClampClamp_s, screen * cb_vPrevRenderScale, 0).r;
    if (input.position.z < depth)
        discard;
    float4 icon = taDif.SampleBias(LinearWrapWrap_s, input.uv, cb_fMipBias);
    return float4(lerp(input.color.rgb, icon.rgb, icon.a), 1.0);
#else
    float3 tool = tDif.SampleBias(LinearWrapWrap_s, input.uv, cb_fMipBias).rgb;
    return float4(tool, 1.0);
#endif
}
#endif
