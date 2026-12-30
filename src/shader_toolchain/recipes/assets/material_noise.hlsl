// Three-corner simplex noise shared by laser displacement, wind and ground tint.
// Callers apply the normalization factor of 130 at different points.
float3 PermuteNoiseCorners(float3 cell)
{
    float3 permutation = cell * cell * 34.0 + cell;
    return permutation - floor(permutation * (1.0 / 289.0)) * 289.0;
}

float SimplexKernel(float2 p)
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

    // Each corner contributes only inside its support radius.
    float3 radius2 = float3(dot(a, a), dot(bc.xy, bc.xy), dot(bc.zw, bc.zw));
    float3 kernel = max(0.5 - radius2, 0.0);
    kernel *= kernel;
    kernel *= kernel;

    // Project the hash onto a diamond, then approximate inverse gradient length.
    float3 x = 2.0 * frac(hash * (1.0 / 41.0)) - 1.0;
    float3 gy = abs(x) - 0.5;
    float3 gx = x - floor(x + 0.5);
    float3 normalization = 1.79284286 - 0.853734732 * (gx * gx + gy * gy);
    float3 weights = kernel * normalization;
    float3 gradient;
    gradient.x = gx.x * a.x + gy.x * a.y;
    gradient.yz = gx.yz * bc.xz + gy.yz * bc.yw;
    return dot(weights, gradient);
}
