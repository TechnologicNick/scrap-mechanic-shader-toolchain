// Undo the exposure curve. Bloom also converts the result to linear light.
float3 ExpandHdrRange(float3 encoded)
{
    float3 color = pow(saturate(encoded), cb_hdr.fPow);
    return saturate(cb_hdr.fRangeRcp * (color - cb_hdr.fBase));
}

float3 DecodeHdrColor(float3 encoded)
{
    return pow(ExpandHdrRange(encoded), 2.2);
}
