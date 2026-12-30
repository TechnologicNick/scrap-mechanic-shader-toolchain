#if PS_TEXTURE_ARRAYS
float3 MaterialLayers(MaterialVaryings input)
{
#if INDEX_IN_UV0
    return input.uv.zzz;
#else
    return vTextureArrayIndices.xyz;
#endif
}
#endif

#if SM_FLOW && !TERRAIN_WATER
struct FlowCoordinates
{
    float2 first;
    float2 second;
    float blend;
};

FlowCoordinates FlowUv(float2 uv)
{
    // Cross-fade two advected UVs half a cycle apart to hide each phase reset.
    float time = cb_flow_map.fFlowSpeed * cb_fTime;
    float firstPhase = frac(time);
    float secondPhase = frac(time + 0.5);
    float2 velocity = tFlowMap.Sample(LinearWrapWrap, uv) * 2.0 - 1.0;
    FlowCoordinates flow;
    flow.first = uv - velocity * firstPhase;
    flow.second = uv - velocity * secondPhase;
    flow.blend = 1.0 - abs(1.0 - secondPhase * 2.0);
    return flow;
}
#endif

#if PS_PERM_DEPTH || PS_PERM_PICKING || PS_PERM_VISUALIZATION
// Depth, ID and visualization passes need coverage without the full surface.
void TestCoverage(MaterialVaryings input)
{
#if PS_LASER
#if PS_PERM_DEPTH && PS_LASER_MASK
    if (tLaserMask.Sample(LinearWrapWrap, input.uv.xy).r < 0.1)
        discard;
#endif
#elif PS_ALPHA_CUTOFF
#if PS_ASG_UV1 || (!PS_ASG_TEX && PS_DIF_UV1)
    float2 uv = input.detailUv;
#else
    float2 uv = input.uv.xy;
#endif
#if PS_CUSTOM_TILING
#if PS_ASG_TEX
    uv *= vTextureTiling.y;
#else
    uv *= vTextureTiling.x;
#endif
#endif
#if PS_FLOW_MAP_UV0
    FlowCoordinates flow = FlowUv(uv);
    float a = tAsg.SampleBias(LinearWrapWrap, flow.first, cb_fMipBias).r;
    float b = tAsg.SampleBias(LinearWrapWrap, flow.second, cb_fMipBias).r;
    float coverage = lerp(a, b, flow.blend);
#elif PS_TEXTURE_ARRAYS
    float3 address = float3(uv, MaterialLayers(input).y);
    float coverage = taAsg.SampleBias(PointWrapWrap, address, cb_fMipBias).r;
#elif PS_HIGH_PRECISION_ALPHA
    float coverage = tAsg.SampleBias(LinearWrapWrap, uv, cb_fMipBias).r;
#elif PS_ASG_TEX
    float coverage = tAsg.SampleBias(PointWrapWrap, uv, cb_fMipBias).r;
#else
    float coverage = tDif.SampleBias(PointWrapWrap, uv, cb_fMipBias).a;
#endif
    if (coverage < 0.5)
        discard;
#endif
}
#endif

#if TRANSFER_CUTOFF && !PS_PERM_PICKING && !PS_PERM_VISUALIZATION && !PS_PERM_WIREFRAME
// Use only the taps within one eighth of the strongest neighbor. This avoids
// smearing the cutout boundary when the dissolve map changes abruptly.
float DissolveSample(MaterialVaryings input)
{
#if PS_DISSOLVE_3D
    float3 scroll = cb_dissolve.vScrollSpeed * cb_fTime;
#if TRANSFER_WORLD_POSITION
    float3 p = input.worldPosition * cb_dissolve.fScale + scroll;
#else
    float3 p = scroll;
#endif
    return tCutoff.Sample(LinearWrapWrap, p);
#else
#if PS_DISSOLVE_UV1
    float2 uv = input.detailUv;
#else
    float2 uv = input.uv.xy;
#endif
    float2 p = uv * cb_dissolve.fScale + cb_dissolve.vScrollSpeed.xy * cb_fTime;
    float4 taps = tCutoff.Gather(LinearWrapWrap, p);
    float2 pairMax = max(taps.xz, taps.yw);
    float threshold = max(pairMax.x, pairMax.y) - 0.125;
    float4 keep = float4(taps > threshold);
    float count = dot(keep, 1.0);
    return bool(count) ? dot(keep * taps, 1.0) / count : 0.0;
#endif
}

float DissolveDistance(MaterialVaryings input)
{
    float mask = DissolveSample(input);
    float cycle = frac(cb_fTime * cb_dissolve.fLoopSpeed + input.cutoff);
    float center = cycle * cb_dissolve.fLoopLength - cb_dissolve.fLoopOffset;
    float distance = center - mask;
    if (abs(distance) >= cb_dissolve.fLength)
        discard;
    return distance;
}
#endif
