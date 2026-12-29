// The long edges extend beyond the viewport so a single triangle covers it.
float4 FullscreenPosition(uint vertexId)
{
    static const float4 positions[3] = {
        float4(-1.0, -1.0, 0.0, 1.0),
        float4( 3.0, -1.0, 0.0, 1.0),
        float4(-1.0,  3.0, 0.0, 1.0)
    };
    return positions[vertexId];
}

float2 FullscreenUv(uint vertexId)
{
    // Cube face composition reads from the lower left. Screen textures
    // use the upper left as their origin, with V increasing downwards.
    static const float2 texcoords[3] = {
#if defined(SM_CUBE_COMPOSITION)
        float2(0.0, 0.0), float2(2.0, 0.0), float2(0.0, 2.0)
#else
        float2(0.0, 1.0), float2(2.0, 1.0), float2(0.0, -1.0)
#endif
    };
    return texcoords[vertexId];
}
