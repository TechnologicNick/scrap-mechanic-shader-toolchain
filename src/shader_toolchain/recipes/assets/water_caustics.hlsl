// Surface shading and underwater shafts use the same flow field. Only a
// light above the surface can project the waves onto the receiver.
float2 WaterFlow(float3 world)
{
    return cb_vWaterScroll + world.xy;
}

float WaterLightDistance(float height, float z)
{
    return cb_vDirectionalLightToWaterWorld.z > 1.1920929e-7
        ? (height - z) / cb_vDirectionalLightToWaterWorld.z : 0.0;
}

// Blend adjacent four-unit depth bands. Each band samples the same
// water normal map at a different scale and softens with increasing depth.
float WaterCausticPattern(float2 waterUv, float lightTravelDistance,
                          float falloffScale, out float3 bands)
{
    float curvedDistance = 0.25 * lightTravelDistance * lightTravelDistance;
    curvedDistance = min(curvedDistance, lightTravelDistance);
    waterUv = cb_vDirectionalLightToWaterWorld.xy * curvedDistance + waterUv;

    float4 distanceBands =
        float4(0.1, 0.05, falloffScale, 0.25) * lightTravelDistance;
    float wholeBand = floor(distanceBands.w);
    float3 bandWindow = float3(-2.0, 1.0, -1.0) + wholeBand;
    bandWindow.xz = 1.0 - saturate(bandWindow.xz * 0.01);

    float firstScale = wholeBand * bandWindow.x;
    firstScale = max(0.1, 1.25 - firstScale * 0.3);
    float secondScale = bandWindow.y * bandWindow.z;
    secondScale = max(0.1, 1.25 - secondScale * 0.3);

    waterUv /= cb_fWaterMapPatchSize;
    distanceBands.xyz = saturate(distanceBands.xyz);
    distanceBands.xy = 1.0 - distanceBands.xy + float2(0.0, 1.0);
    distanceBands.x += distanceBands.x;

    float2 firstNormal = tWaterNormal.SampleLevel(
        LinearWrapWrap, waterUv * firstScale, distanceBands.x);
    float2 secondNormal = tWaterNormal.SampleLevel(
        LinearWrapWrap, waterUv * secondScale, distanceBands.x);
    float bandBlend = (lightTravelDistance - wholeBand * 4.0) * 0.25;
    float2 blendedNormal = lerp(firstNormal, secondNormal, bandBlend);
    blendedNormal = blendedNormal * 2.0 - 1.0;

    bands = distanceBands.xyz;
    return 1.0 - min(1.0, abs(dot(blendedNormal, 1.0)));
}
