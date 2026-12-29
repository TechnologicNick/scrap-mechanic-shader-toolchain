// The depth and history buffers have full-size base levels. The shader loads
// linear depth from mip two and reprojects that sample into the previous view.
void set_volumetric_projection(float* values, uint32_t index, const Options& options) {
    const uint32_t size[] = {std::max(1u, options.width / 4), std::max(1u, options.height / 4)};
    std::memcpy(values + 51 * 4, size, sizeof(size));
    const float camera = float(index % 13) * 0.125f;
    const float motion = index % 4 == 1 ? 0.125f : 0.0f;
    values[15 * 4] = camera;
    values[43 * 4] = camera - motion;
    float* projection = values + 44 * 4;
    projection[11] = -1.0f;
    projection[12] = index % 4 == 3 ? 16.0f : motion - camera;
    projection[15] = 0.0f;
    values[48 * 4] = values[48 * 4 + 1] = 1.0f;
    values[53 * 4 + 1] = index % 5 == 0 ? 1.0f : 0.625f;
}

void set_volumetric_constants(float* values, ConstantBinding binding, uint32_t index,
                              const Options& options) {
    SplitMix64 random{options.seed ^ (uint64_t(index) << 32)};
    if (binding.profile == ConstantProfile::volumetric_cluster) {
        const uint32_t tiles = options.fixture == "volumetric" ? 2 : 1;
        std::memcpy(values + 4, &tiles, sizeof(tiles));
        values[4 * 4] = values[4 * 4 + 1] = float(tiles);
        values[5 * 4] = values[5 * 4 + 1] = 1.0f;
        values[6 * 4 + 3] = 0.75f;
    } else if (binding.profile == ConstantProfile::volumetric_frame) {
        values[7 * 4] = random.unit();
        values[8 * 4 + 2] = 0.25f + random.unit() * 0.75f;
        values[51 * 4 + 3] = random.unit();
        for (size_t component = 0; component < 3; ++component) {
            values[52 * 4 + component] = random.unit();
            values[53 * 4 + component] = 0.08f + random.unit() * 0.25f;
        }
        values[52 * 4 + 3] = 0.5f;
        values[53 * 4 + 3] = 0.7f;
        values[54 * 4] = 0.5f + random.unit();
    } else {
        for (uint32_t id : {0u, 1u, 32u}) {
            float* sphere = values + id * 12;
            sphere[0] = random.unit() - 0.5f;
            sphere[1] = random.unit() - 0.5f;
            sphere[2] = -1.8f;
            sphere[3] = sphere[0] * sphere[0] + sphere[1] * sphere[1]
                      + 1.8f * 1.8f - 1.6f * 1.6f;
            const uint32_t color = id == 0 ? 0xff906000u : id == 1 ? 0x80e0a000u : 0x6090ff00u;
            const uint32_t disabled = (index + id) % 13 == 0 ? 4u : 0u;
            const uint32_t sphere_flags = color | disabled;
            std::memcpy(sphere + 4, &sphere_flags, sizeof(sphere_flags));
            sphere[5] = 1.0f + random.unit();
            sphere[6] = 0.25f + random.unit();
            sphere[7] = 1.0f + random.unit();
            sphere[8] = 1.0f / 1.6f;
            sphere[9] = 0.5f;

            // VolumetricProps places the 255 ten-register cones at c765.
            // A cone pointing down -Z illuminates samples beyond its apex.
            float* cone = values + 765 * 4 + id * 40;
            cone[0] = 0.3f * (random.unit() - 0.5f);
            cone[2] = -1.1f;
            cone[3] = 1.0f / 5.0f;
            cone[6] = -1.0f;
            cone[7] = 1.0f + random.unit();
            cone[8] = 5.0f;
            cone[9] = 1.0f / 6.0f;
            cone[10] = -1.1f;
            cone[11] = 6.1f;
            const uint32_t cookie = index % 3 == 0 ? 0 : (1 + index % 6) << 4;
            const uint32_t cone_flags = color | disabled | cookie;
            std::memcpy(cone + 12, &cone_flags, sizeof(cone_flags));
            cone[13] = 2.0f;
            cone[14] = -1.0f;
            cone[15] = 0.25f + random.unit();
            cone[16] = 1.0f + random.unit();
            cone[17] = 0.25f;
            cone[18] = 0.1f;
            cone[19] = 2.0f;
            cone[20] = cone[25] = 0.25f;
            cone[30] = -0.125f;
            cone[35] = 1.0f;
            cone[36] = 0.125f;
            cone[37] = 0.25f;
            cone[38] = index % 2 == 0 ? 0.5f : 0.0f;
            cone[39] = 0.15f;
        }
    }
}

void fill_volumetric_grid(std::vector<uint32_t>& values, uint32_t index, const Options& options) {
    std::fill(values.begin(), values.end(), 0u);
    const size_t tiles = options.fixture == "volumetric" ? 4 : 1;
    if (values.size() < 17 * tiles) {
        throw std::runtime_error("volumetric structured input needs 17 uint elements per tile");
    }
    for (size_t tile = 0; tile < tiles; ++tile) {
        uint32_t* words = values.data() + tile * 17;
        switch ((index + 3 * tile) % 8) {
        case 1: words[0] = 0x001u; words[1] = 0x2u; break;
        case 2: words[0] = 0x100u; words[9] = 0x1u; break;
        case 3: words[0] = 0x101u; words[1] = words[9] = 0x1u; break;
        case 4: words[0] = 0x002u; words[2] = 0x1u; break;
        case 5: words[0] = 0x200u; words[10] = 0x1u; break;
        case 6: words[0] = 0x202u; words[2] = words[10] = 0x1u; break;
        case 7:
            words[0] = 0x303u;
            words[1] = words[9] = 0x3u;
            words[2] = words[10] = 0x1u;
            break;
        default: break;
        }
    }
}

void fill_volumetric_texture(std::vector<float>& pixels, uint32_t index, const TextureBinding& texture) {
    const uint32_t slot = texture.slot;
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        float* pixel = pixels.data() + i * 4;
        const size_t x = i % texture.width;
        const size_t y = (i / texture.width) % texture.height;
        if (slot == 0 || slot == 5) {
            pixel[0] = index % 11 == 0 ? 0.75f : 4.0f + float(index % 7) * 0.4f;
            if (slot == 5 && index % 4 == 2) pixel[0] *= 0.5f;
        } else if (slot == 2 || slot == 3 || slot == 4 || slot == 7) {
            const size_t slice = i / (texture.width * texture.height);
            pixel[0] = float((x * 19 + y * 11 + slice * 37 + index * 3) % 113) / 112.0f;
            if (slot == 3) pixel[0] *= float(slice + 1) / 6.0f;
        } else if (slot == 8) {
            pixel[0] = index % 7 == 0 ? 1.0f : pixel[0] * 2.0f - 1.0f;
        }
    }
}
