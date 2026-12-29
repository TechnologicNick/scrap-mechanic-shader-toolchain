#if SM_CLUTTER || GBUFFER
float3 DecodeGroundNormal(float2 encoded)
{
    float2 xy = encoded * 2.0 - 1.0;
    float z = 1.0 - abs(xy.x) - abs(xy.y);
    float fold = saturate(-z);
    xy += xy >= 0.0 ? -fold : fold;
    return normalize(float3(xy, z));
}
#endif
