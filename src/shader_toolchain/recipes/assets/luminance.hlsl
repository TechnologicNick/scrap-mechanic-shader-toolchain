// The post filters use Rec. 601 luma weights for RGB.
float Luminance(float3 color)
{
    return dot(color, float3(0.299, 0.587, 0.114));
}
