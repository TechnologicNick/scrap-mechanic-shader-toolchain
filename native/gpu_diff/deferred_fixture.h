// Match the G-buffer, reverse-Z projection and light grid consumed by main_light.
bool is_deferred_light(const Options& options) {
    return options.fixture == "deferred-light" || options.fixture == "deferred-light-ortho";
}

bool is_shadow_map(const Options& options, uint32_t slot) {
    return (options.fixture == "mesh-material" && slot == 12)
        || (options.fixture == "volumetric" && slot == 4)
        || (options.fixture == "indirect-upscale" && slot == 4)
        || (options.fixture == "godrays" && slot == 1)
        || (is_deferred_light(options) && (slot == 5 || slot == 6));
}

void set_deferred_constants(
    float* values, ConstantBinding binding, uint32_t index, const Options& options) {
    set_material_constants(values, binding, index, options);
    SplitMix64 random{options.seed ^ (uint64_t(index) << 32) ^ (binding.slot + 17u)};
    const auto set_uint = [&](size_t offset, uint32_t value) {
        std::memcpy(&values[offset], &value, sizeof(value));
    };
    if (binding.profile == ConstantProfile::projection) {
        const bool ortho = options.fixture == "deferred-light-ortho";
        values[10] = (ortho ? 1.0f : 0.5f) / 499.5f;
        values[11] = ortho ? 0.0f : -1.0f;
        values[14] = 500.0f * values[10];
        values[15] = ortho ? 1.0f : 0.0f;
        values[49 * 4 + 2] = ortho ? 2.0f : 0.72f;
        values[49 * 4 + 3] = ortho ? 1.6f : 0.48f;
        values[50 * 4] = random.unit() - 0.5f;
        values[50 * 4 + 1] = random.unit() - 0.5f;
    } else if (binding.profile == ConstantProfile::main_light_cluster) {
        set_uint(0, 16);
        set_uint(1, 4);
        set_uint(4, 2);
        set_uint(5, 4);
        values[15] = 0.01f;
        values[16] = values[17] = 2.0f;
        values[18] = 4.0f;
        values[22] = float(options.width);
        values[23] = float(options.height);
        values[26] = 95.0f;
        values[27] = 0.7f;
        set_uint(28, (index % 3) ? 0x00010000u : 0u);
    } else if (binding.profile == ConstantProfile::main_light_lights) {
        // IDs 0 and 1 share a word. Light 32 exercises the next word. Mix
        // additive and maximum accumulation, cookies and shadowed spots.
        for (size_t id : {0u, 1u, 32u}) {
            float* ambient = values + id * 8;
            ambient[3] = id == 1 ? 0.25f : 0.02f;
            float* point = values + 510 * 4 + id * 8;
            point[3] = id == 32 ? 0.3f : 0.012f;
            point[6] = 0.4f + 2.0f * random.unit();
            const size_t offset = 1020 * 4 + id * 36;
            float* spot = values + offset;
            spot[2] = id == 32 ? -4.0f : -0.5f;
            spot[3] = id == 1 ? 0.25f : 0.012f;
            spot[6] = id == 32 ? 1.0f : -1.0f;
            const uint32_t cookie = id == 0 ? 1 + index % 15 : 0;
            const uint32_t color = id == 0 ? 0xff906000u : 0x55bb2200u;
            set_uint(offset + 8, color | (cookie << 4) | ((index + (id != 0)) & 1u));
            set_uint(offset + 13, (index + uint32_t(id)) % 4);
            spot[14] = index % 4 == 0 ? 0.0f : 0.25f;
            float* clip = spot + 16;
            clip[0] = clip[5] = index % 3 == 2 ? 1.4f : 0.25f;
            clip[10] = 0.001f;
            clip[14] = 0.3f + 0.4f * random.unit();
            spot[32] = 0.18f;
            spot[33] = 0.25f;
            spot[34] = id == 1 ? 0.0f : 0.5f;
            spot[35] = index % 8 == 3 ? 0.0f : 0.1f;
        }
    } else if (binding.profile == ConstantProfile::material && binding.slot == 12) {
        values[47 * 4 + 3] = 8.0f;
        values[58 * 4 + 1] = 0.015f;
        // Put both sides of the cloud soft edge inside the sampled domain.
        values[82 * 4 + 3] = 80000.0f;
        values[85 * 4 + 2] = (index % 7) ? random.unit() * 0.6f : 1.0f;
        for (size_t layer = 0; layer < 15; ++layer) {
            float* cookie = values + 92 * 4 + layer * 8;
            cookie[4] = 0.05f;
            cookie[5] = (index & 2u) ? 0.35f : cookie[4];
            cookie[6] = random.unit();
        }
    }
}

void fill_deferred_clusters(std::vector<uint32_t>& words, uint32_t index) {
    if (words.size() != 16 * 33) {
        throw std::runtime_error("deferred lighting needs 16 clusters of 33 words each");
    }
    for (uint32_t voxel = 0; voxel < 16; ++voxel) {
        uint32_t* row = words.data() + voxel * 33;
        const uint32_t kind = (index + voxel) % 8;
        row[0] = 0;
        for (uint32_t group = 0; group < 3; ++group) {
            const uint32_t word = group * 8;
            const bool enabled = (kind & (1u << group)) != 0;
            if (enabled) row[0] |= (kind == 7 ? 3u : 1u) << word;
            row[word + 1] = kind == 7 ? 3u : 1u;
            row[word + 2] = 1u;
        }
    }
}

void fill_deferred_texture(std::vector<float>& pixels, uint32_t index,
                           const TextureBinding& texture, const std::string& fixture, SplitMix64& random) {
    const uint32_t slot = texture.slot;
    // Cross both spot filter thresholds and the far-light cutoff. Keep
    // adjacent pixels coherent enough for the cookie derivative estimate.
    constexpr float distances[] = {
        1.0f, 1.6f, 2.5f, 3.1f, 5.0f, 9.0f, 11.8f, 12.2f,
        20.0f, 23.8f, 24.2f, 35.0f, 75.0f, 96.0f, 230.0f, 340.0f};
    for (size_t i = 0; i < pixels.size(); i += 4) {
        const uint32_t x = uint32_t(i / 4) % texture.width;
        const uint32_t y = uint32_t(i / 4) / texture.width;
        for (size_t c = 0; c < 4; ++c) pixels[i + c] = random.unit();
        if (slot == 0) {
            if (index % 3 == 0) pixels[i + 3] = 0.0f;
        } else if (slot == 1 && (index & 1u)) {
            pixels[i] = 0.35f + 0.3f * random.unit();
            pixels[i + 1] = 0.35f + 0.3f * random.unit();
        } else if (slot == 2) {
            const uint32_t model = (x + y + index) % 8;
            const uint32_t profile = (x + 8 * y + 3 * index) % 32;
            pixels[i + 3] = float(model | (profile << 3)) / 255.0f;
        } else if (slot == 3) {
            const float depth = distances[(index + (y / 2) * 3u) % 16];
            pixels[i] = fixture == "deferred-light-ortho"
                ? 1.0f - (depth - 0.5f) / 499.5f
                : (500.0f / depth - 1.0f) * (0.5f / 499.5f);
        }
    }
}
