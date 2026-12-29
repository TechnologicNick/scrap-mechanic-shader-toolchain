// RGBA runs high to low, including picking IDs. Decode the high byte with
// a shift and the other three with a mask. Keeping the two scales separate
// preserves the rounded paint before FXC blends it with another color.
float4 UnpackPaint(uint rgba)
{
#if VS_SKIP_OPTIMIZATION
    float4 bytes = float4((rgba >> 24) & 255, (rgba >> 16) & 255, (rgba >> 8) & 255, rgba & 255);
    return bytes / 255.0;
#else
    float4 paint;
    paint.r = (rgba >> 24) / 255.0;
    paint.gba = float3((rgba >> 16) & 255, (rgba >> 8) & 255, rgba & 255) / 255.0;
    return paint;
#endif
}
