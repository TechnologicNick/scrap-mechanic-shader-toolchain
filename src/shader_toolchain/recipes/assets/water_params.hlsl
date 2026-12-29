cbuffer CB_WATER_PARAMS : register(b1)
{
    struct
    {
        float gravity;
        float2 windDirection;
        float windSpeed;
        float waveAmplitude;
        float patchSize;
        float time;
        float damping;
        float tauDivPatchSize;
        float texelSize;
        float _padding;
    } water : packoffset(c0);
}
