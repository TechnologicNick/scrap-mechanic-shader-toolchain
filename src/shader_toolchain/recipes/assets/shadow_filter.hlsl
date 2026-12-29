// GatherCmp returns the bottom pair in xy and the top pair in wz. A 3x3
// grid of these quads covers all four subpixel offsets of the shadow filter.
float2 FilterEdgeRows(float4 quad, float2 weight)
{
    float4 weighted = quad.wzxy * weight.xyxy;
    return weighted.xz + weighted.yw;
}

// Separate row weights preserve the multiply/add order on both sides of the texel.
void AccumulateRows(inout float2 sum, float2 taps, float y)
{
    sum.x += (1.0 - y) * taps.x;
    sum.y += y * taps.y;
}

float FilterShadowQuads(float2 f,
                        float4 nw, float4 n, float4 ne,
                        float4 w,  float4 c, float4 e,
                        float4 sw, float4 s, float4 se)
{
    float2 rows = float2(1.0 - f.y, f.y);
    float3 shoulder = float3(-0.5, -0.5, 0.5) * f.x + float3(0.5, 1.0, 0.5);

    // Keep the four partial sums separate to preserve the reduction order.
    float2 outer = rows * FilterEdgeRows(n, shoulder.yz);
    AccumulateRows(outer, (nw.zy * shoulder.x), f.y);
    AccumulateRows(outer, (ne.wx * (f.x * 0.5)), f.y);
    AccumulateRows(outer, (w.wx * (1.0 - f.x) + w.zy), f.y);
    AccumulateRows(outer, (c.wy + c.zx), f.y);
    AccumulateRows(outer, (e.zy * f.x + e.wx), f.y);
    AccumulateRows(outer, (sw.zy * shoulder.x), f.y);
    AccumulateRows(outer, FilterEdgeRows(s, shoulder.yz), f.y);
    AccumulateRows(outer, (se.wx * (f.x * 0.5)), f.y);

    float left = 0.5 - f.x * 0.5;
    float2 inner = rows * float2(n.x + n.y, c.z + c.w);
    AccumulateRows(inner, (float2(nw.x, w.w) * left + float2(nw.y, w.z) * shoulder.y), f.y);
    AccumulateRows(inner, (float2(ne.x, e.w) * shoulder.z + float2(ne.y, e.z) * f.x * 0.5), f.y);
    AccumulateRows(inner, (float2(w.x, sw.w) * left + float2(w.y, sw.z) * shoulder.y), f.y);
    AccumulateRows(inner, float2(c.x + c.y, s.z + s.w), f.y);
    AccumulateRows(inner, (float2(e.x, se.w) * shoulder.z + float2(e.y, se.z) * f.x * 0.5), f.y);
    return dot(float4(outer, inner), 1.0) * (1.0 / 17.0);
}

// The seven-tap kernel returns the unnormalized sum. Light shafts
// multiply by caustics before normalization. Surfaces divide in FilterCascade.
float FilterShadowSeven(Texture2DArray<float4> cascades, SamplerComparisonState shadowSampler,
                        float3 uv, float reference, float2 f)
{
    float4 nw = cascades.GatherCmp(shadowSampler, uv, reference, int2(-1, -1));
    float4 ne = cascades.GatherCmp(shadowSampler, uv, reference, int2( 1, -1));
    float4 sw = cascades.GatherCmp(shadowSampler, uv, reference, int2(-1,  1));
    float4 se = cascades.GatherCmp(shadowSampler, uv, reference, int2( 1,  1));

    float2 rows = float2(1.0 - f.y, f.y);
    float3 shoulder;
    shoulder.x = 0.5 - f.x * 0.5;
    shoulder.yz = float2(-0.5, 0.5) * f.x + float2(1.0, 0.5);
    float2 outer = rows * (ne.wx * shoulder.z + ne.zy * f.x * 0.5);
    AccumulateRows(outer, (nw.wx * shoulder.x + nw.zy * shoulder.y), f.y);
    AccumulateRows(outer, (sw.wx * shoulder.x + sw.zy * shoulder.y), f.y);
    AccumulateRows(outer, (se.wx * shoulder.z + se.zy * f.x * 0.5), f.y);
    float2 inner = rows * (float2(ne.y, se.z) * f.x + float2(ne.x, se.w));
    AccumulateRows(inner, (float2(nw.x, sw.w) * (1.0 - f.x) + float2(nw.y, sw.z)), f.y);
    return dot(float4(outer, inner), 1.0);
}
