// Read bytes from low to high. Decals and billboards store RGBA in this
// order, while blocks store an atlas layer followed by RGB.
float4 DecodeTint(uint rgba)
{
    float4 result;
    result.r = (rgba & 255) / 255.0;
    result.g = ((rgba >> 8) & 255) / 255.0;
    result.b = ((rgba >> 16) & 255) / 255.0;
    result.a = (rgba >> 24) / 255.0;
    return result;
}
