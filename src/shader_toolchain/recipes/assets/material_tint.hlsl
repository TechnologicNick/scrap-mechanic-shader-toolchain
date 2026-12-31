// Decals and billboards store red in the low byte and alpha in the high byte.
// Material paint uses the opposite byte order.
float4 DecodeTint(uint rgba)
{
    float4 result;
    result.r = (rgba & 255) / 255.0;
    result.g = ((rgba >> 8) & 255) / 255.0;
    result.b = ((rgba >> 16) & 255) / 255.0;
    result.a = (rgba >> 24) / 255.0;
    return result;
}
