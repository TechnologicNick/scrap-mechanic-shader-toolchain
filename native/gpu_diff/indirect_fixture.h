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

bool is_indirect_light(const Options& options) {
    return options.fixture == "indirect-light" || options.fixture == "indirect-light-ortho";
}

float indirect_history_range(uint32_t index) {
    return index % 3 == 2 ? 400.0f : 64.0f;
}

void set_indirect_constants(float* values, ConstantBinding binding, uint32_t index,
                            const Options& options) {
    const auto set_uint = [&](size_t offset, uint32_t value) {
        std::memcpy(&values[offset], &value, sizeof(value));
    };
    if (binding.slot == 0) {
        // AO settings already describe the half-resolution viewport. Sweep
        // the search radius, horizon exponent and the master fade.
        values[0] = 0.3f + 0.1f * float(index % 7);
        values[1] = 1.4f;
        values[2] = 2.0f;
        values[4] = 0.8f;
        values[5] = 0.6f;
        values[6] = 1.0f;
        values[2 * 4 + 3] = 0.625f * float(options.height);
        values[3 * 4] = index % 13 == 4 ? 0.0f : index % 4 == 2 ? 0.7f : 1.0f;
        values[3 * 4 + 1] = 0.001f * float(1 + index % 10);
        set_uint(6 * 4 + 3, 0x300u);
        for (size_t i = 0; i < 4; ++i) {
            const size_t base = (7 + i * 2) * 4;
            values[base] = (i & 1 ? 1.0f : -1.0f) * (1.0f + float(index % 6));
            values[base + 1] = i & 2 ? 1.25f : -0.75f;
            values[base + 2] = index % 4 ? -0.25f : -5.0f;
            set_uint(base + 4, 8 + uint32_t(i / 2));
            set_uint(base + 5, 1u << (i % 2));
        }
    } else if (binding.slot == 5) {
        set_temporal_constants(values, binding, index);
        const bool ortho = options.fixture == "indirect-light-ortho";
        for (size_t reg : {0u, 44u}) {
            float* m = values + reg * 4;
            m[0] = 0.8f;
            m[5] = 1.25f;
            m[11] = ortho ? 0.0f : -1.0f;
            m[15] = ortho ? 1.0f : 0.0f;
        }
        values[49 * 4] = 0.1f;
        values[49 * 4 + 1] = 800.0f;
        values[50 * 4] = index % 3 ? 0.125f : 0.0f;
        values[50 * 4 + 1] = index % 3 ? -0.08f : 0.0f;
        values[57 * 4] = 2.0f * float(options.width);
        values[57 * 4 + 1] = 2.0f * float(options.height);
        values[60 * 4 + 2] = 0.4f;
        values[60 * 4 + 3] = -0.625f;
        values[61 * 4] = index % 11 == 3 ? 0.0f : index % 4 ? 1.0f : 0.95f;
    } else if (binding.slot == 6) {
        set_uint(0, 16);
        set_uint(1, 4);
        set_uint(4, 2);
        values[3] = 0.0f;
        values[10] = index % 7 == 4 ? 3.0f : index % 3 ? 96.0f : 400.0f;
        values[15] = 1.0f / 800.0f;
        values[16] = values[17] = 2.0f;
        values[18] = 4.0f;
    } else if (binding.slot == 9) {
        values[5 * 4] = indirect_history_range(index);
    } else if (binding.slot == 11) {
        set_material_constants(values, binding, index, options);
        for (size_t i = 0; i < 2; ++i) {
            float* probe = values + i * 40;
            probe[9] = float((index + i) % 2);
            probe[10] = float((index + i) % 4 != 2);
            const float extent = index % 4 == 1 ? 6.0f : i ? 32.0f : 120.0f;
            for (size_t axis = 0; axis < 3; ++axis) {
                probe[4 + axis] = probe[25 + axis] = extent;
                probe[12 + axis] = -extent;
                probe[16 + axis] = extent;
            }
        }
    } else if (binding.slot == 12) {
        set_material_constants(values, binding, index, options);
        values[8 * 4 + 2] = 0.5f + 0.25f * float(index % 5);
        values[8 * 4 + 3] = float(index % 9) / 8.0f;
    }
}

void fill_indirect_clusters(std::vector<uint32_t>& values, uint32_t index) {
    if (values.size() != 16 * 33) throw std::runtime_error("expected a 2x2x4 indirect light grid");
    std::fill(values.begin(), values.end(), 0u);
    for (size_t i = 0; i < 16; ++i) {
        uint32_t* words = values.data() + i * 33;
        // Empty clusters, individual lights, and overlapping local/fallback probes.
        const uint32_t phase = uint32_t(i) + index;
        words[9] = phase % 4;
        words[10] = (phase / 2) % 4;
        words[25] = (phase * 3) % 4;
        words[0] = (words[9] ? 0x100u : 0u) | (words[10] ? 0x200u : 0u)
            | (words[25] ? 0x01000000u : 0u);
    }
}

// Construct consistent full-resolution HZB, half-resolution AO and history
// samples. A sloped plane and a step edge select different search mips.
float indirect_depth(float u, float v, uint32_t index) {
    constexpr float distances[] = {
        3.0f, 0.7f, 1.0f, 1.5f, 2.0f, 3.25f, 5.0f, 8.0f,
        12.0f, 24.0f, 48.0f, 67.0f, 150.0f, 330.0f, 480.0f, 510.0f,
    };
    const float base = distances[index % 16];
    if (index % 8 == 7 && v < 0.125f) return 800.0f;
    switch ((index / 2) % 4) {
    case 1: return base + 0.0005f * (u + v);
    case 2: return base * (1.0f + 0.025f * (u + 2.0f * v));
    case 3: return base + (u < 0.5f ? 0.0f : 0.5f);
    default: return base;
    }
}

void fill_indirect_texture(std::vector<float>& pixels, uint32_t index,
                           const TextureBinding& texture, SplitMix64& random) {
    const float range = indirect_history_range(index);
    const float inv_width = 1.0f / float(texture.width);
    const float inv_height = 1.0f / float(texture.height);
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        float* p = pixels.data() + 4 * i;
        const uint32_t x = uint32_t(i % texture.width);
        const uint32_t y = uint32_t(i / texture.width) % texture.height;
        const float u = (float(x) + 0.5f) * inv_width;
        const float v = (float(y) + 0.5f) * inv_height;
        const float noise = random.unit();
        const bool mirror = index % 8 == 0;
        switch (texture.slot) {
        case 0:
            if (mirror) {
                // Bisect the view and a horizontal reflected ray. This puts
                // enough taps inside the glossy cone to sample the SSR image.
                const float vx = (u * 2.0f - 1.0f) * 1.25f;
                const float vy = (1.0f - v * 2.0f) * 0.8f;
                const float nx = std::sqrt(1.0f + vx * vx + vy * vy) - vx;
                const float inv = 0.5f / (nx + std::abs(vy) + 1.0f);
                p[0] = 0.5f + nx * inv;
                p[1] = 0.5f - vy * inv;
            } else {
                p[0] = 0.22f + 0.5f * u + 0.06f * noise;
                p[1] = 0.15f + 0.7f * v;
            }
            break;
        case 1:
            p[0] = std::sqrt((indirect_depth(u, v, index) - 0.1f) / 499.9f);
            break;
        case 2:
            p[0] = indirect_depth(u, v, index);
            break;
        case 3: {
            constexpr uint32_t tags[] = {0, 2, 6, 7, 86, 239, 240, 242};
            p[0] = mirror ? 1.0f : u;
            p[1] = mirror ? 1.0f : v;
            p[3] = float(tags[(x / 8 + y / 12 + index) % 8]) / 255.0f;
            break;
        }
        case 4:
            p[0] = noise;
            break;
        case 5: case 6: case 7:
            p[0] = 0.1f + 0.9f * noise;
            p[1] = u * u;
            p[2] = v * 1.5f;
            p[3] = 0.02f + 0.6f * noise;
            break;
        case 8: {
            // Same 6:5:5 luminance/chroma word as ssgi_codec.hlsl.
            const uint32_t word = ((12 + (x + index) % 28) << 10)
                | ((8 + (y + index) % 15) << 5) | (9 + uint32_t(13.0f * noise));
            p[0] = float(word) / 65535.0f;
            float z = indirect_depth(u, v, index);
            if (!mirror) z *= 1.1f - 0.24f * u + 0.01f * noise;
            p[1] = std::sqrt((std::min(range, z) - 0.1f) / (range - 0.1f));
            break;
        }
        case 9: case 10:
            p[0] = u;
            p[1] = 1.0f - v;
            p[2] = noise;
            p[3] = v;
            break;
        case 11:
            p[0] = u < 0.25f ? 0.0f : u > 0.75f ? 1.0f : noise;
            break;
        case 12:
            p[0] = u < 0.3f ? -1.0f : v < 0.5f ? 0.0f : noise;
            break;
        default: throw std::runtime_error("unrecognized indirect texture");
        }
    }
}
