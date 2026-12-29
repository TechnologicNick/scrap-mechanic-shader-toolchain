// CB_AO_SETTINGS shared by the indirect lighting and denoising passes.
void set_ao_settings(float* values, uint32_t index, const Options& options) {
    const float width = float(options.width), height = float(options.height);
    const float scale = index % 4 == 1 ? 0.75f : 1.0f;
    values[3 * 4] = 1.0f;
    values[3 * 4 + 1] = 0.01f + float(index % 5) * 0.005f;
    values[3 * 4 + 2] = 1.0f / width;
    values[3 * 4 + 3] = -1.0f / height;
    std::memcpy(&values[4 * 4], &options.width, sizeof(options.width));
    std::memcpy(&values[4 * 4 + 1], &options.height, sizeof(options.height));
    values[4 * 4 + 2] = values[4 * 4 + 3] = scale;
    values[5 * 4] = scale - 0.5f / width;
    values[5 * 4 + 1] = scale - 0.5f / height;
    values[6 * 4] = values[6 * 4 + 1] = 1.0f / scale;
}

void fill_denoise_texture(std::vector<float>& pixels, uint32_t index, const TextureBinding& texture) {
    const uint32_t slot = texture.slot;
    if (slot != 1 && slot != 3) return;
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        const uint32_t x = uint32_t(i % texture.width), y = uint32_t(i / texture.width);
        if (slot == 1) {
            // A shallow ramp, a discontinuity and a strip at the far plane.
            const float edge = index % 3 && x >= texture.width / 2 ? 0.15f : 0.0f;
            const float slope = index % 2 ? 0.00015f : 0.002f;
            pixels[i * 4] = y == 0 && index % 4 == 0
                ? 1.0f : 0.10f + edge + slope * float(x + 2 * y);
        } else {
            pixels[i * 4] = float((x + index) % 9) / 8.0f;
        }
    }
}

float previous_depth_range(uint32_t index) {
    return index % 2 ? 32.0f : 100.0f;
}

void set_temporal_constants(float* values, ConstantBinding binding, uint32_t index) {
    if (binding.slot == 9) {
        values[5 * 4] = 64.0f;
        values[5 * 4 + 1] = previous_depth_range(index);
        return;
    }
    if (binding.slot != 5) return;

    // Alternate stable, moving and off-screen history. Use non-square
    // frustum corners to exercise both axes of the reprojection.
    const float movement = index % 5 == 3 ? 0.6f : index % 5 == 4 ? 5.0f : 0.0f;
    values[15 * 4] = movement;
    values[48 * 4] = values[49 * 4 + 2] = 1.25f;
    values[48 * 4 + 1] = values[49 * 4 + 3] = 0.8f;
    for (size_t reg : {28u, 44u}) {
        float* matrix = values + reg * 4;
        matrix[0] = 0.8f;
        matrix[5] = 1.25f;
        matrix[11] = -1.0f;
        matrix[15] = 0.0f;
    }
    values[53 * 4 + 2] = values[53 * 4 + 3] = 1.0f;
    values[56 * 4] = values[56 * 4 + 1] = index % 4 ? 1.0f : 0.75f;
    values[59 * 4 + 3] = float(index % 7) / 6.0f;
}

void fill_temporal_texture(std::vector<float>& pixels, uint32_t index, const TextureBinding& texture) {
    const uint32_t slot = texture.slot;
    const float depth = index % 16 == 15 ? 1024.0f : 2.0f + 0.25f * float(index % 7);
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        float* pixel = pixels.data() + i * 4;
        const uint32_t x = uint32_t(i % texture.width), y = uint32_t(i / texture.width);
        if (slot == 0) {
            const float history = depth + (x >= texture.width / 2 ? 2.0f : 0.0f);
            pixel[1] = std::sqrt((history - 0.1f) / (previous_depth_range(index) - 0.1f));
        } else if (slot == 1 || slot == 4) {
            pixel[0] = depth;
            if (index % 5 == 1) pixel[0] += 0.02f * float(x + y);
            if (slot == 4 && index % 5 == 2) pixel[0] += x < texture.width / 2 ? 0.2f : 2.0f;
        } else if (slot == 3 && x < texture.width / 4) {
            pixel[0] = -1.0f;
        }
    }
}

// The cross filter reads linear view depth and compares it to four squared
// depth samples. Use plateaus with shallow slopes, edges, and a background.
float upscale_depth(uint32_t x, uint32_t y, uint32_t index, const TextureBinding& texture) {
    constexpr float depths[] = {0.6f, 0.9f, 1.2f, 1.7f, 2.4f, 3.2f, 5.0f, 10.0f};
    const float base = depths[(index / 2) % 8];
    if (y == 0 && index % 4 == 3) return 500.0f;
    if (x >= texture.width / 2 && index % 3 == 2) return base + 3.0f;
    return base + float(x + 2 * y) * (index % 2 ? 0.002f : 0.0001f);
}

void set_upscale_constants(float* values, ConstantBinding binding, uint32_t index,
                           const Options& options) {
    const float width = float(options.width), height = float(options.height);
    if (binding.slot == 0) {
        values[0] = values[1] = index % 4 == 1 ? 0.75f : 1.0f;
        values[2] = 1.0f - 0.5f / width;
        values[3] = 1.0f - 0.5f / height;
        for (uint32_t i = 0; i < 4; ++i) {
            uint32_t channel = (i + index) % 4;
            std::memcpy(values + 4 + i, &channel, sizeof(channel));
        }
    } else if (binding.slot == 5) {
        set_temporal_constants(values, binding, index);
        values[10] = 0.5f / 499.5f;
        values[14] = 500.0f * values[10];
        values[50 * 4] = index % 3 == 0 ? 0.15f : -0.2f;
        values[50 * 4 + 1] = 0.1f;
        values[50 * 4 + 2] = 1.0f / 499.5f;
        values[55 * 4 + 2] = values[54 * 4];
        values[55 * 4 + 3] = values[54 * 4 + 1];
        values[57 * 4] = width;
        values[57 * 4 + 1] = height;
        values[61 * 4] = index % 8 == 3 ? 0.0f : 0.95f;
    } else if (binding.slot == 12) {
        set_material_constants(values, binding, index, options);
        std::memcpy(values + 2 * 4 + 3, &index, sizeof(index));
        values[8 * 4 + 2] = index % 3 == 2 ? 1.0f : 0.6f;
    }
}

void fill_upscale_texture(std::vector<float>& pixels, uint32_t index,
                          const TextureBinding& texture, SplitMix64& random) {
    const uint32_t slot = texture.slot;
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        float* pixel = pixels.data() + i * 4;
        const uint32_t x = uint32_t(i % texture.width);
        const uint32_t y = uint32_t(i / texture.width) % texture.height;
        if (slot == 2 || slot == 7 || slot == 12) {
            float depth = upscale_depth(x, y, index, texture);
            if (slot == 7) {
                if (index % 5 == 4) depth += 0.25f;
                depth = std::sqrt((depth - 0.1f) / 499.9f);
            } else if (slot == 12) {
                // Both sides of the comparison between HZB and device depth.
                depth *= x < texture.width / 2 ? 0.9f : 1.25f;
                depth = (500.0f / depth - 1.0f) * (0.5f / 499.5f);
            }
            pixel[0] = depth;
        } else if (slot == 4 || slot == 8) {
            pixel[0] = random.unit();
            pixel[1] = random.unit();
        } else if (slot == 9) {
            // A valid center can still border a disocclusion in the gathered quad.
            const bool moving = x < texture.width / 4 || (x + 3 * y + index) % 11 == 0;
            pixel[0] = moving ? -1.0f : 0.7f * random.unit();
        } else if (slot != 5) {
            // Decorrelate payloads from their histories and from one another.
            for (size_t c = 0; c < 4; ++c) {
                pixel[c] = 0.55f * pixel[c] + 0.45f * random.unit();
            }
            if (slot == 10 && index % 5 == 1) pixel[0] = 0.0f;
        }
    }
}
