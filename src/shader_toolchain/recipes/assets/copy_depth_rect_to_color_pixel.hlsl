// SM_BINDINGS_BEGIN
cbuffer CB_RECT : register(b0)
{
    struct
    {
        float x;
        float y;
        float width;
        float height;
    } rectangle : packoffset(c0);
}

Texture2D<float> inputDepth : register(t0);
// SM_BINDINGS_END

float mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float2 origin = float2(rectangle.x, rectangle.y);
    float2 extent = float2(rectangle.width, rectangle.height);
    uint2 sourcePixel = (uint2)(uv * extent + origin);
    return inputDepth.Load(uint3(sourcePixel, 0));
}
