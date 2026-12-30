// SM_BINDINGS_BEGIN
#include "include/water_params.hlsl"

RWTexture2D<float2> tSpectrum : register(u0);
// SM_BINDINGS_END

uint PermuteRandom(uint state)
{
    uint shift = (state >> 28) + 4;
    uint word = ((state >> shift) ^ state) * 0x108ef2d9u;
    return (word >> 22) ^ word;
}

uint NextRandom(uint state)
{
    state = state * 0x2c9277b5u + 0xac564b05u;
    return PermuteRandom(state);
}

uint PixelSeed(uint2 pixel)
{
    uint seed = pixel.x * 1973u + 3242u;
    seed = pixel.y * 9277u + seed;
    seed = seed + 0x0000684bu;
    return (pixel.y ^ pixel.x) * 4801u + seed;
}

[numthreads(32, 32, 1)]
void mainCS(uint3 dispatchThreadId : SV_DispatchThreadID)
{
    uint2 pixel = dispatchThreadId.xy;
    // Phillips spectrum for this wave vector and wind direction.
    float windLength = cb_waterParams.fWindSpeed * cb_waterParams.fWindSpeed / cb_waterParams.fGravity;
    // Phillips spectrum for this wave vector and wind direction.
    float windLengthSquared = windLength * windLength;

    float2 waveVector = (float2(pixel) - SIZE * 0.5) * cb_waterParams.fTauDivPatchSize;
    float waveNumberSquared = dot(waveVector, waveVector);
    float spectrum = exp2(
        1.44269502 * (-1.0 / (windLengthSquared * waveNumberSquared))
    );
    spectrum = cb_waterParams.fWaveAmplitude * spectrum;
    spectrum = spectrum / (waveNumberSquared * waveNumberSquared);

    float reciprocalWaveNumber = rsqrt(waveNumberSquared);
    float waveNumber = sqrt(waveNumberSquared);
    float2 waveDirection = reciprocalWaveNumber * waveVector;
    float directionalAlignment = dot(waveDirection, cb_waterParams.vWindDirection);
    directionalAlignment = directionalAlignment * directionalAlignment;
    spectrum = spectrum * directionalAlignment;
    spectrum = waveNumber >= 1.0e-6 ? spectrum : 0.0;
    spectrum = 0.5 * spectrum;

    // Box-Muller transform of the two per-texel random numbers.
    uint firstRandom = NextRandom(PixelSeed(pixel));
    uint secondRandom = NextRandom(firstRandom);
    float uniformRadius = max(
        1.1920929e-7, float(firstRandom) * 2.32830644e-10
    );
    float gaussianRadius = sqrt(-1.38629436 * log2(uniformRadius));
    float angle = float(secondRandom) * 1.46291812e-9;
    float sine;
    float cosine;
    sincos(angle, sine, cosine);

    float amplitude = sqrt(spectrum);
    tSpectrum[pixel] = float2(cosine, sine)
        * gaussianRadius * amplitude;
}
