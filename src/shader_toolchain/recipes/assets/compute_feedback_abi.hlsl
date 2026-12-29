cbuffer cb : register(b0)
{
    uint2 cb_vuMaxPixel : packoffset(c0);
    uint2 cb_vuPrevMaxPixel : packoffset(c0.z);
    uint cb_uDispatchCount : packoffset(c1);
    float3 _cbPadding : packoffset(c1.y);
}
