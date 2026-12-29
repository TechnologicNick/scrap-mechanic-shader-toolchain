#if SM_FORWARD_PASS
#if SM_CLUSTERED && PS_SHADER_QUALITY_HIGH
float3 IndirectLight(float2 uv)
{
#if TERRAIN_WATER
    float3 indirect = tIndirect.SampleLevel(LinearClampClamp_s, uv, 0).rgb;
#else
    float3 indirect = tIndirect.SampleLevel(PointClampClamp_s, uv, 0).rgb;
#endif
    float luminance = dot(indirect, float3(0.299, 0.587, 0.114));
    return (indirect * 1.13) * (luminance * 0.2 + 1.4);
}
#endif

#if PS_PERM_TRANSPARANT_BEHIND
struct ForwardOutput
{
    float3 weightedColor : SV_Target0;
    float2 coverageWeight : SV_Target1;
};

ForwardOutput AccumulateBehind(float3 color, float alpha, float depth, float3 weightColor)
{
    // Weighted transparency favors saturation and proximity to the camera.
    float3 contrast = abs(weightColor.xxy - weightColor.zyz);
    float weight = (depth + (contrast.x + contrast.y + contrast.z)) * alpha;
    ForwardOutput output;
    output.weightedColor = weight * color;
    output.coverageWeight = float2(weight * alpha, weight);
    return output;
}
#else
struct ForwardOutput
{
    float4 color : SV_Target0;
    float4 glow : SV_Target1;
};

ForwardOutput WriteForward(float3 color, float glow, float alpha)
{
    ForwardOutput output;
    output.color = float4(color, alpha);
    output.glow = float4(glow, 0, 0, alpha);
    return output;
}
#endif

#if (PS_PERM_TRANSPARANT_BEHIND && !TERRAIN_WATER) || (PS_PERM_FORWARD_BEHIND && !PS_HOLOGRAM) || (PS_PERM_FORWARD && PS_LASER)
void TestSceneDepth(float3 screen)
{
    float depth = tDepth.SampleLevel(PointClampClamp_s, screen.xy, 0).r;
    if (screen.z < depth)
        discard;
}
#endif

#if PS_PERM_TRANSPARANT_SURFACE && !TERRAIN_WATER
// Mirror samples at the edge of the portion of the frame used this pass.
float2 FrameUv(float2 uv)
{
    return min(cb_vRenderScale, uv) - max(0.0, uv - cb_vUvLimit);
}
#endif
#endif
