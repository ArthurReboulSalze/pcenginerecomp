// One fragment pass over the completed guest RGB frame.
// SDL GPU's main texture uses slot 0. The renderer supplies UVs at location 1.
#ifdef PCE_SPIRV
[[vk::combinedImageSampler]][[vk::binding(0,2)]]
#endif
Texture2D frame_texture : register(t0, space2);
#ifdef PCE_SPIRV
[[vk::combinedImageSampler]][[vk::binding(0,2)]]
#endif
SamplerState frame_sampler : register(s0, space2);

cbuffer Presentation : register(b0, space3) {
    float4 settings; // CRT, smooth reconstruction, LCD grid, color effect
    float4 effects; // scanline, phosphor mask, LCD grid, vignette strengths
    float4 color; // brightness, saturation, dedither, reserved
};

// Dedither (#109): pce/dedither.hpp defines this rule on the CPU and the two
// must stay in step. A texel is the middle of an alternation when its left and
// right neighbours match and it does not. It blends halfway (at strength 1)
// toward its neighbours only when a neighbour is the middle of one too, so
// dither runs blend and a lone one-pixel line stays sharp. Loads clamp to the
// frame like the sampler, so edge texels never blend. Comparison is exact.
float3 texel_at(int x, int y, int last_x) {
    return frame_texture.Load(int3(clamp(x, 0, last_x), y, 0)).rgb;
}
bool same(float3 a, float3 b) { return all(a == b); }
bool middle(float3 left, float3 centre, float3 right) {
    return same(left, right) && !same(centre, left);
}
float3 dedithered(float3 far_left, float3 left, float3 centre, float3 right, float3 far_right, float strength) {
    bool blend = middle(left, centre, right) &&
                 (middle(far_left, left, centre) || middle(centre, right, far_right));
    return blend ? lerp(centre, left, 0.5 * strength) : centre;
}
// Dedithered texels x and x+1 of one row, from the six texels x-2..x+3.
void dedithered_pair(int x, int y, int last_x, float strength, out float3 first, out float3 second) {
    float3 t0 = texel_at(x - 2, y, last_x), t1 = texel_at(x - 1, y, last_x), t2 = texel_at(x, y, last_x);
    float3 t3 = texel_at(x + 1, y, last_x), t4 = texel_at(x + 2, y, last_x), t5 = texel_at(x + 3, y, last_x);
    first = dedithered(t0, t1, t2, t3, t4, strength);
    second = dedithered(t1, t2, t3, t4, t5, strength);
}

float4 main(
#ifdef PCE_SPIRV
    [[vk::location(0)]]
#endif
    float4 vertex_color : TEXCOORD0,
#ifdef PCE_SPIRV
    [[vk::location(1)]]
#endif
    float2 uv : TEXCOORD1) : SV_Target {
    uint width, height;
    frame_texture.GetDimensions(width, height);
    float2 size = float2(width, height);
    float2 texel = uv * size - 0.5;
    float2 footprint = clamp(fwidth(texel), 0.00390625, 1.0);

    // Preserve the center of each texel while limiting the blend to one
    // output pixel around its edge. Downscaling uses normal bilinear samples.
    float2 fraction = frac(texel);
    float2 edge = saturate((fraction - 0.5) / footprint + 0.5);
    if (settings.y > 0.5) {
        // Cubic interpolation over the full texel interval with zero
        // slope at the two sample centers.
        edge = smoothstep(0.0, 1.0, fraction);
    }
    float3 rgb;
    if (color.z > 0.0) {
        // The sampler's bilinear blend, over dedithered texels. Rows clamp
        // like the sampler; a column outside the frame dedithers as its edge.
        int2 base = int2(floor(texel));
        int2 last = int2(width, height) - 1;
        float3 a0, a1, b0, b1;
        dedithered_pair(base.x, clamp(base.y, 0, last.y), last.x, color.z, a0, a1);
        dedithered_pair(base.x, clamp(base.y + 1, 0, last.y), last.x, color.z, b0, b1);
        rgb = lerp(lerp(a0, a1, edge.x), lerp(b0, b1, edge.x), edge.y);
    } else {
        float2 sample_uv = (floor(texel) + edge + 0.5) / size;
        rgb = frame_texture.Sample(frame_sampler, sample_uv).rgb;
    }

    if (settings.x > 0.5) {
        float scanline = 0.5 + 0.5 * cos(6.28318530718 * texel.y);
        float strength = (1.0 - smoothstep(0.35, 0.75, footprint.y)) * effects.x;
        float2 centered = 2.0 * uv - 1.0;
        float vignette = saturate(1.0 - effects.w * dot(centered * centered, centered * centered));
        rgb *= (1.0 - strength * (1.0 - scanline)) * vignette;
    }
    if (settings.z > 0.5) {
        float2 distance_to_center = abs(frac(texel + 0.5) - 0.5);
        float2 grid = smoothstep(0.28, 0.5, distance_to_center);
        float strength = (1.0 - smoothstep(0.25, 0.75, max(footprint.x, footprint.y))) * effects.z;
        rgb *= 1.0 - strength * max(grid.x, grid.y);
    }
    if (settings.w == 1.0) {
        rgb = dot(rgb, float3(0.299, 0.587, 0.114)).xxx;
    } else if (settings.w == 2.0) {
        // A horizontal UV derivative is one drawable pixel. The resulting
        // triads start at the edge of the viewport and follow its columns.
        float pixel_x = uv.x / max(abs(ddx(uv.x)), 1.0e-8);
        float column = floor(frac(pixel_x / 3.0) * 3.0);
        rgb *= float3(column == 0.0 ? 1.0 : 1.0-effects.y,
                      column == 1.0 ? 1.0 : 1.0-effects.y,
                      column == 2.0 ? 1.0 : 1.0-effects.y);
    }
    rgb = saturate(lerp(dot(rgb, float3(0.299, 0.587, 0.114)).xxx, rgb, color.y) * color.x);
    return float4(rgb, 1.0) * vertex_color;
}
