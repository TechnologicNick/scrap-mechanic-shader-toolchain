// RGBA runs high to low, including picking IDs. The middle two bytes
// share a bit-field extraction. Alpha is the unshifted low byte.
float4 UnpackPaint(uint rgba)
{
#if VS_SKIP_OPTIMIZATION
    float4 bytes = float4((rgba >> 24) & 255, (rgba >> 16) & 255, (rgba >> 8) & 255, rgba & 255);
    return bytes / 255.0;
#else
    float4 paint;
    paint.r = (rgba >> 24) / 255.0;
    paint.gb = float2((rgba >> 16) & 255, (rgba >> 8) & 255) / 255.0;
    paint.a = (rgba & 255) / 255.0;
    return paint;
#endif
}
