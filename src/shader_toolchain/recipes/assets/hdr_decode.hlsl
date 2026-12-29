// Undo the exposure curve before applying bloom in linear space.
float3 ExpandHdrRange(float3 encoded)
{
    float3 color = pow(saturate(encoded), hdr.exponent);
    return saturate(hdr.inverseRange * (color - hdr.baseValue));
}

float3 DecodeHdrColor(float3 encoded)
{
    return pow(ExpandHdrRange(encoded), 2.2);
}
