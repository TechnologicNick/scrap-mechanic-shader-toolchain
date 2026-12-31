#if PARALLAX
float SurfaceHeight(uint layer, float2 uv, float height, float midpoint, float mip)
{
    float depth = 1.0 - taHeight.SampleLevel(LinearWrapWrap, float3(uv, layer), mip).r;
    return midpoint - height * depth;
}

// Trace a short segment centered on the unperturbed surface. The original
// shader uses a fractional step count, then refines the last crossing.
// Return the hit UV and its signed height relative to that surface.
float3 TraceHeight(uint id, float3 ray, float amount, float projectionWeight,
                   float distance, float fade, float2 uv)
{
    uint layer = cb_materialSet.arrSurfaces[id].uHeightIndex;
    float scale = amount * projectionWeight * cb_materialSet.arrSurfaces[id].fParallaxHeight;
    float height = max(0.0001, scale * fade);
    float3 segment = ray * height;
    float midpoint = height * 0.5;
    float steps = (fade * segment.z) * -8.0 + 16.0;
    steps = clamp(steps * (1.0 - min(1.0, distance * 0.01)), 1.0, 16.0);
    float3 start = float3(uv, 0) + segment * 0.5;
    float3 delta = segment / steps;
    float mip = 1.0 - ray.z * height;
    float3 pointOnRay = start - delta;
    float current = SurfaceHeight(layer, pointOnRay.xy, height, midpoint, mip);
    float previous = current;
    [loop]
    for (int step = 1; step < steps; ++step)
    {
        if (pointOnRay.z < current)
            break;
        pointOnRay -= delta;
        previous = current;
        current = SurfaceHeight(layer, pointOnRay.xy, height, midpoint, mip);
    }
    float after = current - pointOnRay.z;
    float before = previous - (pointOnRay.z + delta.z);
    float span = after - before;
    const float epsilon = 1.192092896e-7;
    float t = abs(span) > epsilon ? after / span : 0.5;
    return pointOnRay + t * delta;
}
#endif
