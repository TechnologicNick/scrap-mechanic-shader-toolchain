// SM_BINDINGS_BEGIN
cbuffer CB_PARAMS : register(b0)
{
    struct
    {
        float fTime;
        float __padd0;
        float __padd1;
        float __padd2;
        float4 vColor;
    } cb_param;
}

SamplerState LinearClampClamp : register(s6);
Texture2D<float4> tIn : register(t0);
// SM_BINDINGS_END

float4 mainPS(
    float4 position : SV_Position0, float2 unscaledUv : UNSCALED_UV0
) : SV_Target0
{
    float sine;
    float cosine;
    sincos(5.0 * cb_param.fTime, sine, cosine);
    float2 centered = unscaledUv.yx - 0.5;
    float2 rotated;
    rotated.x = centered.y * cosine - centered.x * sine;
    rotated.y = centered.x * cosine + centered.y * sine;
    float2 sampleUv = rotated + 0.5;
    return cb_param.vColor * tIn.Sample(LinearClampClamp, sampleUv);
}
