// The same three-corner simplex noise drives the XY waves and XZ glitches.
float3 PermuteNoiseCorners(float3 cell)
{
    float3 permutation = cell * cell * 34.0 + cell;
    return permutation - floor(permutation * (1.0 / 289.0)) * 289.0;
}

float LaserNoise(float2 p)
{
    const float skew = 0.366025418;
    const float unskew = 0.211324871;
    float2 cell = floor(p + dot(p, float2(skew, skew)));
    float2 a = p - cell + dot(cell, float2(unskew, unskew));
    float2 middle = a.x > a.y ? float2(1, 0) : float2(0, 1);
    float4 bc = a.xyxy + float4(unskew, unskew, -0.577350269, -0.577350269);
    bc.xy -= middle;

    cell -= floor(cell * (1.0 / 289.0)) * 289.0;
    float3 row = PermuteNoiseCorners(cell.y + float3(0, middle.y, 1));
    float3 hash = PermuteNoiseCorners(row + cell.x + float3(0, middle.x, 1));

    // Project the hash onto a diamond, then approximate inverse gradient length.
    float3 x = 2.0 * frac(hash * (1.0 / 41.0)) - 1.0;
    float3 gy = abs(x) - 0.5;
    float3 gx = x - floor(x + 0.5);
    float3 normalization = 1.79284286 - 0.853734732 * (gx * gx + gy * gy);
    float3 gradient;
    gradient.x = gx.x * a.x + gy.x * a.y;
    gradient.yz = gx.yz * bc.xz + gy.yz * bc.yw;
    float3 radius2 = float3(dot(a, a), dot(bc.xy, bc.xy), dot(bc.zw, bc.zw));
    float3 kernel = max(0.5 - radius2, 0.0);
    kernel *= kernel;
    kernel *= kernel;
    return 130.0 * dot(normalization * kernel, gradient);
}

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
#if TRANSFER_COLOR
    // Both samples reuse the time terms. The single-sample pass reuses the slice.
    float wavePhase = position.y * size + cb_fTime * -speed;
    float slicePhase = position.y * size + cb_fTime * speed;
#else
    float wavePhase = cb_fTime * -speed + position.y * size;
    float slicePhase = cb_fTime * speed + position.y * size;
#endif
    float noise = LaserNoise(position.xy * cb_laser_displacement.fWaveNoiseIntensity);
    LaserMotion motion;
    motion.wave = noise * sin(position.y + cb_fTime * speed) * strength * step(0.5, sin(wavePhase));
#if VS_LASER_GLITCH
    float glitch = LaserNoise(position.xz + cb_fTime * cb_laser_displacement.fGlitchSpeed);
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
    return step(0.9, sin((frequency - offset) * cb_fTime))
         * step(0.5, sin(frequency * cb_fTime));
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
    float amount = LaserFlicker() * LaserAmount(motion);
    float4 color = cb_laser_displacement.vDisplacementColor;
    return amount * color.rgb * color.a / max(cb_laser_displacement.fDisplacementStrength, 0.01);
}
#endif
