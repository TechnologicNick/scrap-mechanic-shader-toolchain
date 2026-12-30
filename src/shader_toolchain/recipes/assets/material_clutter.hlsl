// The full mesh and distant billboard share the same scale seed and ground tint.
uint HashInstance(uint seed)
{
    uint value = seed * 0x2c9277b5u + 0xac564b05u;
    value = (value >> ((value >> 28) + 4)) ^ value;
    value *= 0x108ef2d9u;
    return (value >> 22) ^ value;
}

float3 ClutterTint(uint colorAndSlot, float noise)
{
    float3 paint = UnpackPaint(colorAndSlot).rgb;
    return paint * (noise * 10.4 + 0.96);
}
