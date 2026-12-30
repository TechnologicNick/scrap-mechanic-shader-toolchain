#if VS_LASER_DISPLACEMENT
struct LaserMotion
{
    float wave;
    float glitchGate;
    float sliceGate;
};

float LaserAmount(LaserMotion motion)
{
    float strength = cb_laser_displacement.fDisplacementStrength;
    float amount = motion.glitchGate * strength + motion.wave;
    return mad(motion.sliceGate, strength, amount);
}

LaserMotion SampleLaserMotion(float3 position)
{
    float speed = cb_laser_displacement.fDisplacementSpeed;
    float strength = cb_laser_displacement.fDisplacementStrength;
    float size = cb_laser_displacement.fSliceSize;
    float noise = 130.0 * SimplexKernel(position.xy * cb_laser_displacement.fWaveNoiseIntensity);
#if TRANSFER_COLOR
    // Both samples reuse the time terms. The single-sample pass reuses the slice.
    float wavePhase = position.y * size + cb_fTime * -speed;
    float slicePhase = position.y * size + cb_fTime * speed;
#else
    float wavePhase = cb_fTime * -speed + position.y * size;
    float slicePhase = cb_fTime * speed + position.y * size;
#endif
    LaserMotion motion;
    float wave = sin(position.y + cb_fTime * speed) * noise * strength;
    motion.wave = step(0.5, sin(wavePhase)) * wave;
#if VS_LASER_GLITCH
    float glitch = 130.0 * SimplexKernel(position.xz + cb_fTime * cb_laser_displacement.fGlitchSpeed);
    motion.glitchGate = step(0.8, sin(glitch));
#else
    motion.glitchGate = 0.0;
#endif
    motion.sliceGate = step(0.5, sin(slicePhase));
    return motion;
}

float LaserFlicker()
{
    float frequency = -cb_laser_displacement.fFlickerFrequencyValue;
    float offset = cb_laser_displacement.fFlickerFrequencyOffset;
    return step(0.5, sin(frequency * cb_fTime))
         * step(0.9, sin((frequency - offset) * cb_fTime));
}

float3 DisplaceLaser(float3 position, float3 normal, float uvY, out float offset)
{
    LaserMotion motion = SampleLaserMotion(position);
    float strength = cb_laser_displacement.fDisplacementStrength;
    float3 displacement = motion.glitchGate * strength * normal + motion.wave * normal;
    displacement += motion.sliceGate * strength * cb_laser_displacement.vSliceDirection;
    float range = cb_laser_displacement.fDisplacementFadeRange;
    float fade = 1.0 - saturate((uvY - cb_laser_displacement.fDisplacementFadeValue + range) / range);
    offset = LaserAmount(motion);
    return position + displacement * LaserFlicker() * fade;
}

#if TRANSFER_COLOR
// The emission uses a second evaluation at the displaced position.
float3 LaserEmission(float3 displaced)
{
    LaserMotion motion = SampleLaserMotion(displaced);
    float amount = LaserAmount(motion) * LaserFlicker();
    float4 color = cb_laser_displacement.vDisplacementColor;
    return amount * color.rgb * color.a / max(cb_laser_displacement.fDisplacementStrength, 0.01);
}
#endif
#endif
