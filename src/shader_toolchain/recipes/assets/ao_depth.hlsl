// cmp_hzb_hdr writes three AO mips with a fixed 0.1 to 500 view-depth
// range. Indirect lighting, denoising and upscaling all read this encoding.
// The radiance history uses a separate range from the HDR constants.
static const float AO_DEPTH_NEAR = 0.1;
static const float AO_DEPTH_RANGE = 499.9;

float EncodeAoDepth(float depth)
{
    return sqrt(saturate((depth - AO_DEPTH_NEAR) * (1.0 / AO_DEPTH_RANGE)));
}

float DecodeAoDepth(float encoded)
{
    return encoded * encoded * AO_DEPTH_RANGE + AO_DEPTH_NEAR;
}

float4 DecodeAoDepthQuad(float4 encoded)
{
    return encoded * encoded * AO_DEPTH_RANGE + AO_DEPTH_NEAR;
}
