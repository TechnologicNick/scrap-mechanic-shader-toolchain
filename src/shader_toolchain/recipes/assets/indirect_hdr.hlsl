float3 CompressIndirectHdr(float3 color)
{
    color *= 0.884955764;
    float luminance = dot(color, float3(0.299, 0.587, 0.114));
    return color / mad(luminance, 0.2, 1.4);
}
