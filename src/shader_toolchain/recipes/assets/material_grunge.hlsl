#if SM_GRUNGE
// The first two volumes compete by height. The third volume cuts holes in
// the result at full quality. Only the first layer supplies the visible mask.
float GrungeMask(float3 world)
{
    float first = tGrunge1.Sample(LinearWrapWrap, world * cb_grunge.fSizeLayer1Rcp).r;
    float height1 = first * cb_grunge.fOpacityLayer1;
    float second = tGrunge2.Sample(LinearWrapWrap, world * cb_grunge.fSizeLayer2Rcp).r;
    float height2 = second * cb_grunge.fOpacityLayer2;
    float threshold = max(height1, height2) - cb_grunge.fHeightFactor;
    float weight1 = max(0.0, height1 - threshold);
    float weight2 = max(0.0, height2 - threshold);
    float mask = (first * weight1) / max(0.0001, weight1 + weight2);
#if !PS_SHADER_QUALITY_MEDIUM
    float holes = tGrunge3.Sample(LinearWrapWrap, world * cb_grunge.fSizeLayer3Rcp).r;
    mask -= holes * cb_grunge.fOpacityLayer3;
#endif
    return saturate(mask);
}

float2 GrungeResponse(float2 response, float mask)
{
    float gloss = lerp(response.y, cb_grunge.fGloss, mask);
    float specular = lerp(response.x, cb_grunge.fReflect, mask);
    return float2(specular, gloss);
}
#endif
