cbuffer cb : register(b0)
{
    uint2 cb_vuMaxPixel;
    uint2 cb_vuPrevMaxPixel;
    uint cb_uDispatchCount;
    float3 _cbPadding;
}
