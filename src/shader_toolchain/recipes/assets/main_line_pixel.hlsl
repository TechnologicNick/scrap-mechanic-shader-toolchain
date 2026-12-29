#if PS_END_FADE
float EndMask(LineVaryings input)
{
    float profile = 1.0 - abs(input.along * 2.0 - 1.0);
    return saturate((profile * input.segmentLength) * 4.0);
}
#endif

#if !PS_PERM_DEPTH && !PS_FADE_BEHIND
float4 LineDiffuse(LineVaryings input)
{
    float2 uv = input.uv;
    uv.x += cb_fTime * fScroll;
    return tDif.Sample(LinearWrapWrap_s, uv);
}
#endif

#if PS_PERM_DEPTH
void commonPS(LineVaryings input) {}
#elif PS_PERM_FORWARD || PS_PERM_FORWARD_BEHIND
struct ForwardLine
{
    float4 color : SV_Target0;
    float4 auxiliary : SV_Target1;
};

ForwardLine commonPS(LineVaryings input)
{
#if PS_PERM_FORWARD_BEHIND
    if (input.screen.z < tDepth.SampleLevel(PointClampClamp_s, input.screen.xy, 0).r)
        discard;
#endif
    ForwardLine output;
    output.color = float4(input.color * LineDiffuse(input).rgb, 1.0);
    output.auxiliary = float4(0, 0, 0, 1);
    return output;
}
#else
float4 commonPS(LineVaryings input) : SV_Target0
{
#if PS_FADE_BEHIND
    float sceneZ = tDepth.Sample(PointClampClamp_s, input.screen.xy).r;
    float2 depth = cb_xViewToProjection._m23 / (float2(sceneZ, input.screen.z) + cb_xViewToProjection._m22);
    float separation = depth.y - depth.x;
    float behind = separation < 0.0 ? 0.75 : 0.0;
    float fade = saturate(1.0 - separation * 0.04) * 0.25 + behind;
    float4 diffuse = tDif.Sample(LinearWrapWrap_s, input.uv);
    return float4(input.color * diffuse.rgb, (diffuse.a * EndMask(input)) * fade);
#elif PS_PERM_OVERLAY
    float2 uv = input.position.xy / float2(cb_vuViewportSize);
    float sceneZ = tDepth.SampleLevel(LinearClampClamp_s, uv * cb_vPrevRenderScale, 0).r;
    if (input.position.z < sceneZ)
        discard;
    return float4(input.color * LineDiffuse(input).rgb, 1.0);
#else
    float4 diffuse = LineDiffuse(input);
    if (diffuse.a < 0.5)
        discard;
    return float4(input.color * diffuse.rgb, EndMask(input) * diffuse.a);
#endif
}
#endif
