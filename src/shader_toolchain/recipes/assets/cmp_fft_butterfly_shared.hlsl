// SM_BINDINGS_BEGIN
#if HORIZONTAL
#include "include/water_params.hlsl"
#endif

Texture2D<float2> inputSpectrum : register(t0);
#if HORIZONTAL
RWTexture2D<float2> transformedSpectrum : register(u0);
#else
RWTexture2D<float> heightField : register(u0);
#endif
// SM_BINDINGS_END

groupshared float2 fftValues[2 * SIZE];

float2 RotateComplex(float2 value, float sine, float cosine)
{
    return float2(
        value.x * cosine - value.y * sine,
        value.y * cosine + value.x * sine);
}

#if HORIZONTAL
float2 EvolveSpectrum(uint2 pixel)
{
    // Bit-reverse both axes here so the column pass can read in order.
    uint2 reversed = reversebits(pixel) >> (32 - STAGES);
    uint2 negative = (SIZE - reversed) & (SIZE - 1);
    float2 positiveSpectrum = inputSpectrum.Load(uint3(reversed, 0));
    float2 negativeSpectrum = inputSpectrum.Load(uint3(negative, 0));

    float2 waveVector = (float2(pixel) - SIZE * 0.5) * water.tauDivPatchSize;
    float phase = water.time * sqrt(water.gravity * length(waveVector));
    float sine, cosine;
    sincos(phase, sine, cosine);
    return RotateComplex(positiveSpectrum, sine, cosine)
        + RotateComplex(negativeSpectrum, -sine, cosine);
}
#endif

// All lanes alternate between two banks. A stage finishes before the next
// starts reading its results, including the final read after the loop.
float2 InverseTransform(uint lane, float2 inputValue)
{
    fftValues[lane] = inputValue;
    GroupMemoryBarrierWithGroupSync();
    uint sourceBank = 0;
    [unroll]
    for (uint span = 2; span <= SIZE; span <<= 1)
    {
        uint halfSpan = span >> 1;
        uint position = lane & (span - 1);
        bool lowerHalf = position < halfSpan;
        uint partner = lowerHalf ? lane + halfSpan : lane - halfSpan;
        float2 current = fftValues[sourceBank + lane];
        float2 other = fftValues[sourceBank + partner];

        uint twiddleIndex = position & (halfSpan - 1);
        float angle = 6.28318548 * float(twiddleIndex) / float(span);
        float sine, cosine;
        sincos(angle, sine, cosine);
        float2 result = lowerHalf
            ? current + RotateComplex(other, sine, cosine)
            : other - RotateComplex(current, sine, cosine);
        uint destinationBank = sourceBank ^ SIZE;
        fftValues[destinationBank + lane] = result;
        GroupMemoryBarrierWithGroupSync();
        sourceBank = destinationBank;
    }
    return fftValues[sourceBank + lane];
}

[numthreads(SIZE, 1, 1)]
void mainCS(uint3 thread : SV_DispatchThreadID)
{
#if HORIZONTAL
    float2 spectrum = EvolveSpectrum(thread.xy);
    transformedSpectrum[thread.xy] = InverseTransform(thread.x, spectrum);
#else
    float2 spectrum = inputSpectrum.Load(uint3(thread.yx, 0));
    float2 wave = InverseTransform(thread.x, spectrum);
    float checkerboard = ((thread.x ^ thread.y) & 1) ? -1.0 : 1.0;
    heightField[thread.yx] = checkerboard * wave.x * (1.0 / SIZE);
#endif
}
