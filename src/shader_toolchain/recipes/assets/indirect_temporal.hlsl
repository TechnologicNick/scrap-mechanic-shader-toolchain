// Previous-frame brightness and lighting are sampled at the reprojected
// position. A negative volatility marks motion with little depth change.
struct TemporalHistory
{
    float volatility;
    float discontinuity;
    float2 scaledUv;
    float2 viewUv;
};

float3 HistoryBounds(float3 world)
{
    return mul(cb_xPrevWorldToViewProjection, float4(world, 1.0)).xyw;
}

// The combined matrix tests visibility. The two separate transforms for
// the texture lookup round differently near texel boundaries.
TemporalHistory ProjectHistory(float3 world, out float3 bounds)
{
    TemporalHistory history = (TemporalHistory)0;
    float3 previousView = mul(cb_xPrevWorldToView, float4(world, 1.0)).xyz;
    bounds = HistoryBounds(world);
    float3 clip = mul(cb_xPrevViewToProjection, float4(previousView, 1.0)).xyw;
    float2 previousUv = (clip.xy / clip.z) * float2(0.5, -0.5) + 0.5;
    history.scaledUv = cb_vRenderScale * previousUv;
    history.viewUv = cb_vInvRenderScale * history.scaledUv;
    return history;
}

TemporalHistory EvaluateTemporalHistory(
    float depth, float2 uv, float3 view, float depthMip)
{
    TemporalHistory history = (TemporalHistory)0;
    float3 world = mul(viewToWorld, float4(view, 1.0)).xyz;

    // The SSGI resolve also needs the projection after an off-screen exit.
    // For volatility alone the bounds check can reject the pixel first.
    float3 bounds;
#if PS_SSGI
    history = ProjectHistory(world, bounds);
#else
    bounds = HistoryBounds(world);
#endif
    if (!all(abs(bounds.xy) < bounds.z))
    {
        history.volatility = 1.0;
        history.discontinuity = 1.0;
        return history;
    }

    float3 normal = normalize(cross(ddy_coarse(view), ddx_coarse(view)));
    float upward = saturate(10.0 * (mul((float3x3)viewToWorld, normal).z - 0.9));
    float scale = HistoryToleranceScale(cb_f720To4K);
    float threshold = DepthTolerance(depth, scale);
#if !PS_SSGI
    history = ProjectHistory(world, bounds);
#endif
    float distance = max(0.0, depth - 2.0);
    float tolerance = max(0.01 * distance * distance, mad(upward, 0.1, 0.001));

    float2 historyUv = cb_vPrevRenderScale * history.viewUv;
    float previousDepth = tPrevHzb.SampleLevel(LinearClampClamp, historyUv, depthMip);
    float2 previousScreen = float2(
        history.viewUv.x, mad(-history.scaledUv.y, cb_vInvRenderScale.y, 1.0));
    float2 previousRay = cb_vPrevViewCorner * (previousScreen * 2.0 - 1.0);
    float3 previousWorld = mul(cb_xPrevViewToWorld,
        float4(previousRay * previousDepth, -previousDepth, 1.0)).xyz;
    float displacement = length(world - previousWorld);

    float4 neighbors = tPrevHzb.Gather(LinearClampClamp, uv);
    float depthDelta = abs(dot(neighbors, 0.25) - depth);
    bool moved = tolerance < displacement;
    bool depthChanged = threshold < depthDelta;

    float previous = tPrevVolatile.SampleLevel(LinearClampClamp, historyUv, 0.0);
    bool invalid = previous < 0.0;
    float change = depthChanged ? 1.0 : -1.0;
    // Preserve the four-term reduction even on the single-channel target.
    float mean = dot(previous.xxxx, 0.25);
    float attenuation = lerp(0.96, 0.92, saturate(depth / 6.0));
    float decayed = invalid ? 1.0 : mean * attenuation;
    const float noiseFloor = 12.0 / 127.0;
    decayed = noiseFloor >= decayed ? 0.0 : decayed;

    history.volatility = moved ? change : decayed;
    history.discontinuity = abs(history.volatility) > 0.1 ? 1.0 : 0.0;
    return history;
}

#if PS_SSGI
float3 ResolveIndirect(float depth, float2 viewUv, TemporalHistory history,
                       float scale, out float depthScale)
{
    float2 motion = mad(-history.scaledUv, cb_vInvRenderScale, viewUv);
    float2 motionUv = history.viewUv + history.discontinuity * motion;
    float2 packed = tSSGIPrePass.SampleLevel(
        PointClampClamp, cb_vPrevRenderScale * motionUv, 0.0);

    float3 radiance = UnpackRadiance(packed.x);

    // History and output use different depth ranges.
    float previousDepthSquared = packed.y * packed.y;
    depthScale = cb_hdr.fMaxDepth - 0.1;
    float previousDepth = mad(previousDepthSquared, cb_hdr.fPrevMaxDepth - 0.1, 0.1);
    float depthTolerance = 4.0 * DepthTolerance(previousDepth, scale);
    float3 cameraDelta = viewToWorld._m03_m13_m23 - cb_xPrevViewToWorld._m03_m13_m23;
    float tolerance = max(depthTolerance, length(cameraDelta));
    float agreement = 1.0 - min(1.0, abs(depth - previousDepth) / tolerance);
    float3 moving = radiance * agreement;

    float2 historyUv = cb_vPrevRenderScale * history.viewUv;
    float3 stationary = UnpackRadiance(
        tSSGIPrePass.SampleLevel(PointClampClamp, historyUv, 0.0).x);
    float blend = mad(abs(history.volatility), -0.375, 0.5);
    return lerp(moving, stationary, blend);
}

float3 ReprojectHdr(TemporalHistory history, float3 indirect)
{
    float2 historyUv = cb_vPrevRenderScale * history.viewUv;
    float3 color = CompressIndirectHdr(tPrevHdr.SampleLevel(LinearClampClamp, historyUv, 0.0));
    color *= max(1.0, dot(indirect, 1.0 / 3.0) * 0.125);
    return color * mad(1.0 - abs(history.volatility), 0.2, 0.8);
}
#endif

struct TemporalOutput
{
    float volatility : SV_Target0;
#if PS_SSGI
    float2 packedIndirectAndDepth : SV_Target1;
    float3 previousHdr : SV_Target2;
#endif
};

TemporalOutput mainPS(float4 position : SV_Position, float2 uv : UV0,
                      float2 viewUv : UNSCALED_UV0)
{
#if PS_ULTRA
    const float depthMip = 1.0;
#else
    const float depthMip = 2.0;
#endif
    float depth = tHzb.SampleLevel(PointClampClamp, uv, depthMip);
    float3 view = ReconstructViewPosition(viewUv, depth);
#if PS_SSGI
    float scale = HistoryToleranceScale(cb_f720To4K);
#endif
    TemporalHistory history = EvaluateTemporalHistory(depth, uv, view, depthMip);
    TemporalOutput output;
    output.volatility = history.volatility;
#if PS_SSGI
    if (depth > 800.0)
    {
        output.packedIndirectAndDepth = CASCADE_SKY;
        output.previousHdr = 0.0;
        return output;
    }

    float depthScale;
    float3 indirect = ResolveIndirect(depth, viewUv, history, scale, depthScale);
    float encodedRadiance = EncodeCascadeIndirect(indirect);
    float encodedDepth = sqrt(saturate((depth - 0.1) / depthScale));
    output.packedIndirectAndDepth = float2(encodedRadiance, encodedDepth);
    output.previousHdr = ReprojectHdr(history, indirect);
#endif
    return output;
}
