// SM_BINDINGS_BEGIN
cbuffer CB_RECT : register(b0)
{
    struct
    {
        float x;
        float y;
        float width;
        float height;
    } cb_rect;
}

Texture2D<float> tIn : register(t0);
// SM_BINDINGS_END

float mainPS(float4 position : SV_Position0, float2 uv : UV0) : SV_Target0
{
    float2 origin = float2(cb_rect.x, cb_rect.y);
    float2 extent = float2(cb_rect.width, cb_rect.height);
    uint2 sourcePixel = (uint2)(uv * extent + origin);
    return tIn.Load(uint3(sourcePixel, 0));
}
