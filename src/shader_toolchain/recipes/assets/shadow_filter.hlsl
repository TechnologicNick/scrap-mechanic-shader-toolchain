#if SM_DEFERRED_LIGHT && !PS_SHADOW_QUALITY_OFF
#if PS_DIRECTIONAL_LIGHT
#define SM_CLOUD_SHADOW 1
#if !PS_TEMPORAL_AO_CASCADE
#define SM_CASCADES 1
#endif
#endif
#if !PS_SHADER_QUALITY_LOW
#define SM_SPOT_FILTER 1
#endif
#elif (PS_SHADER_QUALITY_HIGH && (SM_GLASS_PASS || (PS_PERM_GFORWARD && PS_GLASS_OPAQUE))) || SM_WATER_SHADOWS
#define SM_CLOUD_SHADOW 1
#if SM_GLASS_PASS || SM_WATER_SHADOWS
#define SM_CASCADES 1
#endif
#endif

// Separate row weights preserve the multiply/add order on both sides of the texel.
void AccumulateRows(inout float2 sum, float2 taps, float y)
{
    sum.x += (1.0 - y) * taps.x;
    sum.y += y * taps.y;
}

#if SM_SPOT_FILTER || ((SM_CASCADES || VS_SHADOWS) && !PS_SHADER_QUALITY_LOW)
// Both the spot atlas and the cascade array use the same 17-tap filter.
// The caller fixes the texture type. FXC emits one gather per quad.
struct ShadowTap
{
    float3 uv;
    float reference;
    bool atlas;
};

float4 GatherShadowQuad(ShadowTap tap, int2 offset)
{
#if SM_SPOT_FILTER
#if SM_CASCADES || VS_SHADOWS
    if (tap.atlas)
#endif
        return tShadowAtlas.GatherCmp(sShadowSamplerLinear, tap.uv.xy, tap.reference, offset);
#endif
#if SM_CASCADES || VS_SHADOWS
    return taCascades.GatherCmp(sShadowSamplerLinear, tap.uv, tap.reference, offset);
#endif
}

// GatherCmp stores the bottom pair in xy and the top pair in wz.
float2 FilterEdgeRows(float4 quad, float2 weight)
{
    float4 weighted = weight.xyxy * quad.wzxy;
    return weighted.xz + weighted.yw;
}

// A 3x3 grid of quads covers all four subpixel offsets. Stream one
// row at a time, keeping two pairs of sums in the original reduction order.
float FilterShadowQuads(float2 f, ShadowTap tap)
{
    // North row. The outside taps get half the weight of the interior.
    float4 nw = GatherShadowQuad(tap, int2(-2, -2));
    float invY = 1.0 - f.y;
    float invX = 1.0 - f.x;
    float right = f.x * 0.5;
    float3 shoulder = float3(-0.5, -0.5, 0.5) * f.x + float3(0.5, 1.0, 0.5);
    float2 west = nw.zy * shoulder.x;
    float westInner = nw.y * shoulder.y;

    float4 n = GatherShadowQuad(tap, int2(0, -2));
    float2 north = FilterEdgeRows(n, shoulder.yz);
    float2 outer;
    outer.x = invY * west.x + invY * north.x;
    outer.y = f.y * west.y + f.y * north.y;

    float4 ne = GatherShadowQuad(tap, int2(2, -2));
    AccumulateRows(outer, ne.wx * right, f.y);

    // Middle row. Keep the lower edges for the next pair of inner sums.
    float4 w = GatherShadowQuad(tap, int2(-2, 0));
    AccumulateRows(outer, w.wx * invX + w.zy, f.y);
    float left = 0.5 - f.x * 0.5;
    float nwEdge = nw.x * left + westInner;
    float2 wEdge = w.wx * left + shoulder.y * w.zy;

    float4 c = GatherShadowQuad(tap, int2(0, 0));
    float2 middle = c.xw + c.yz;
    AccumulateRows(outer, middle.yx, f.y);
    float2 inner;
    inner.x = invY * nwEdge + invY * (n.x + n.y);
    inner.y = f.y * middle.y + f.y * wEdge.x;

    float4 e = GatherShadowQuad(tap, int2(2, 0));
    AccumulateRows(outer, e.zy * f.x + e.wx, f.y);
    float neEdge = ne.x * shoulder.z + f.x * ne.y * 0.5;
    inner.x += invY * neEdge;
    float2 eEdge = e.wx * shoulder.z + f.x * e.zy * 0.5;
    inner.y += f.y * eEdge.x;

    // South row. Each quad completes the sum for its column.
    float4 sw = GatherShadowQuad(tap, int2(-2, 2));
    AccumulateRows(outer, sw.zy * shoulder.x, f.y);
    inner.x += invY * wEdge.y;
    inner.y += f.y * (sw.w * left + shoulder.y * sw.z);

    float4 s = GatherShadowQuad(tap, int2(0, 2));
    AccumulateRows(outer, FilterEdgeRows(s, shoulder.yz), f.y);
    inner.x += invY * middle.x;
    inner.y += f.y * (s.w + s.z);

    float4 se = GatherShadowQuad(tap, int2(2, 2));
    AccumulateRows(outer, se.wx * right, f.y);
    inner.x += invY * eEdge.y;
    inner.y += f.y * (se.w * shoulder.z + se.z * f.x * 0.5);
    return dot(float4(outer, inner), 1.0) * (1.0 / 17.0);
}
#endif

// The seven-tap kernel returns the unnormalized sum. Light shafts
// multiply by caustics before normalization. Surfaces divide in FilterCascade.
float FilterShadowSeven(Texture2DArray<float4> cascades, SamplerComparisonState shadowSampler,
                        float3 uv, float reference, float2 f)
{
    // The top two quads seed the outer ring. Keep the two rows separate
    // until the final dot product to preserve the reduction order.
    float4 nw = cascades.GatherCmp(shadowSampler, uv, reference, int2(-1, -1));
    float invY = 1.0 - f.y;
    float invX = 1.0 - f.x;
    float3 shoulder;
    shoulder.x = 0.5 - f.x * 0.5;
    shoulder.yz = float2(-0.5, 0.5) * f.x + float2(1.0, 0.5);
    float2 west = nw.wx * shoulder.x + nw.zy * shoulder.y;

    float4 ne = cascades.GatherCmp(shadowSampler, uv, reference, int2( 1, -1));
    float2 east = ne.wx * shoulder.z + ne.zy * f.x * 0.5;
    float2 outer;
    outer.x = invY * west.x + invY * east.x;
    outer.y = f.y * west.y + f.y * east.y;

    // Each lower quad finishes its side of the inner ring.
    float4 sw = cascades.GatherCmp(shadowSampler, uv, reference, int2(-1,  1));
    AccumulateRows(outer, sw.wx * shoulder.x + shoulder.y * sw.zy, f.y);
    float2 left;
    left.x = nw.x * invX + nw.y;
    left.y = sw.w * invX + sw.z;

    float4 se = cascades.GatherCmp(shadowSampler, uv, reference, int2( 1,  1));
    AccumulateRows(outer, se.wx * shoulder.z + se.zy * f.x * 0.5, f.y);
    float2 inner;
    inner.x = invY * left.x + invY * (ne.y * f.x + ne.x);
    inner.y = f.y * left.y + f.y * (se.z * f.x + se.w);
    return dot(float4(outer, inner), 1.0);
}
