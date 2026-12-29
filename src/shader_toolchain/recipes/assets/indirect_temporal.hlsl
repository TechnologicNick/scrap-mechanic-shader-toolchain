// Previous-frame brightness and lighting are sampled at the reprojected
// position. A negative volatility marks motion with little depth change.
struct TemporalHistory
{
    float volatility;
    float discontinuity;
    float2 scaledUv;
    float2 viewUv;
};

float3 ReconstructViewPosition(float depth, float2 uv)
{
    float2 screen = uv * float2(1.0, -1.0) + float2(0.0, 1.0);
    float2 ray = cb_vNearFarViewCorner.zw * (screen * 2.0 - 1.0);
    return float3(ray * depth, -depth);
}

float DepthTolerance(float depth)
{
    float scale = mad(cb_f720To4K, -0.02, 0.03);
    return clamp((depth * depth) * scale, 0.01, 0.5);
}

TemporalHistory EvaluateTemporalHistory(
    float depth, float2 uv, float2 viewUv, float depthMip)
{
    TemporalHistory history;
    float3 view = ReconstructViewPosition(depth, viewUv);
    float3 world = mul(viewToWorld, float4(view, 1.0)).xyz;
    float3 previousView = mul(cb_xPrevWorldToView, float4(world, 1.0)).xyz;
    float3 clip = mul(cb_xPrevViewToProjection, float4(previousView, 1.0)).xyw;
    float2 previousUv = (clip.xy / clip.z) * float2(0.5, -0.5) + 0.5;
    history.scaledUv = cb_vRenderScale * previousUv;
    history.viewUv = cb_vInvRenderScale * history.scaledUv;

    // The visibility test uses the combined matrix. The texture coordinates
    // use two separate transforms, which round differently.
    float3 bounds = mul(cb_xPrevWorldToViewProjection, float4(world, 1.0)).xyw;
    if (!all(abs(bounds.xy) < bounds.z))
    {
        history.volatility = 1.0;
        history.discontinuity = 1.0;
        return history;
    }

    float3 normal = normalize(cross(ddy_coarse(view), ddx_coarse(view)));
    float upward = saturate(10.0 * (mul((float3x3)viewToWorld, normal).z - 0.9));
    float distance = max(0.0, depth - 2.0);
    float tolerance = max(0.01 * distance * distance, mad(upward, 0.1, 0.001));

    float2 historyUv = cb_vPrevRenderScale * history.viewUv;
    float previousDepth = tPrevHzb.SampleLevel(LinearClampClamp_s, historyUv, depthMip);
    float2 previousScreen = float2(
        history.viewUv.x, mad(-history.scaledUv.y, cb_vInvRenderScale.y, 1.0));
    float2 previousRay = cb_vPrevViewCorner * (previousScreen * 2.0 - 1.0);
    float3 previousWorld = mul(cb_xPrevViewToWorld,
        float4(previousRay * previousDepth, -previousDepth, 1.0)).xyz;
    bool moved = tolerance < length(world - previousWorld);

    float4 neighbors = tPrevHzb.Gather(LinearClampClamp_s, uv);
    bool depthChanged = DepthTolerance(depth) < abs(dot(neighbors, 0.25) - depth);
    float previous = tPrevVolatile.SampleLevel(LinearClampClamp_s, historyUv, 0.0);
    float attenuation = mad(saturate(depth / 6.0), -0.0399999619, 0.96);
    float decayed = previous < 0.0 ? 1.0 : dot(previous.xxxx, 0.25) * attenuation;
    decayed = 0.0944881886 >= decayed ? 0.0 : decayed;

    history.volatility = moved ? (depthChanged ? 1.0 : -1.0) : decayed;
    history.discontinuity = abs(history.volatility) > 0.1 ? 1.0 : 0.0;
    return history;
}

#if PS_SSGI
float3 UnpackRadiance(float encoded)
{
    return DecodeCascadeIndirect(uint(encoded * CASCADE_PACK_SCALE + 0.5));
}

float3 ResolveIndirect(float depth, float2 viewUv, TemporalHistory history)
{
    float2 motion = mad(-history.scaledUv, cb_vInvRenderScale, viewUv);
    float2 motionUv = history.viewUv + history.discontinuity * motion;
    float2 packed = tSSGIPrePass.SampleLevel(
        PointClampClamp_s, cb_vPrevRenderScale * motionUv, 0.0);

    // Decode the stored depth using the previous frame's depth range.
    float previousDepth = mad(packed.y * packed.y, cb_hdr.fPrevMaxDepth - 0.1, 0.1);
    float3 cameraDelta = viewToWorld._m03_m13_m23 - cb_xPrevViewToWorld._m03_m13_m23;
    float tolerance = max(length(cameraDelta), 4.0 * DepthTolerance(previousDepth));
    float agreement = 1.0 - min(1.0, abs(depth - previousDepth) / tolerance);
    float3 moving = UnpackRadiance(packed.x) * agreement;

    float2 historyUv = cb_vPrevRenderScale * history.viewUv;
    float3 stationary = UnpackRadiance(
        tSSGIPrePass.SampleLevel(PointClampClamp_s, historyUv, 0.0).x);
    float blend = mad(abs(history.volatility), -0.375, 0.5);
    return lerp(moving, stationary, blend);
}

float3 ReprojectHdr(TemporalHistory history, float3 indirect)
{
    float2 historyUv = cb_vPrevRenderScale * history.viewUv;
    float3 color = tPrevHdr.SampleLevel(LinearClampClamp_s, historyUv, 0.0) * 0.884955764;
    float luminance = dot(color, float3(0.299, 0.587, 0.114));
    color /= mad(luminance, 0.2, 1.4);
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
    float depth = tHzb.SampleLevel(PointClampClamp_s, uv, depthMip);
    TemporalHistory history = EvaluateTemporalHistory(depth, uv, viewUv, depthMip);
    TemporalOutput output;
    output.volatility = history.volatility;
#if PS_SSGI
    if (depth > 800.0)
    {
        output.packedIndirectAndDepth = float2(495.0 / 65535.0, 1.0);
        output.previousHdr = 0.0;
        return output;
    }

    float3 indirect = ResolveIndirect(depth, viewUv, history);
    float encodedDepth = sqrt(saturate((depth - 0.1) / (cb_hdr.fMaxDepth - 0.1)));
    output.packedIndirectAndDepth = float2(EncodeCascadeIndirect(indirect), encodedDepth);
    output.previousHdr = ReprojectHdr(history, indirect);
#endif
    return output;
}
