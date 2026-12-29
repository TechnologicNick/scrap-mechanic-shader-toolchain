bool is_mesh_material(const Options& options) {
    return options.fixture == "mesh-material" || options.fixture == "terrain-surface";
}

uint32_t voxel_surface(uint32_t slot, uint32_t index) {
    return (index + slot * 7) % 60;
}

void set_voxel_chunk(float* values, uint32_t index) {
    values[0] = -4.0f;
    values[1] = -3.0f;
    values[2] = -2.0f;
    for (uint32_t slot = 0; slot < 6; ++slot) {
        uint32_t surface = voxel_surface(slot, index);
        std::memcpy(&values[8 + slot], &surface, sizeof(surface));
        std::memcpy(&values[16 + surface], &slot, sizeof(slot));
    }
}

// Mesh fixtures use the reflected CB_PROJECTION, CB_PERFRAME and
// CB_REFLECTIONS layouts. A separate seed per slot distinguishes swapped
// material buffers of the same size, such as tiling and flow parameters.
void set_material_constants(
    float* values, ConstantBinding binding, uint32_t index, const Options& options) {
    SplitMix64 random{
        options.seed ^ (uint64_t(index) << 32) ^ (binding.slot + 1u)};
    const auto set_uint = [&](size_t offset, uint32_t value) {
        std::memcpy(&values[offset], &value, sizeof(value));
    };
    if (binding.profile == ConstantProfile::decals) {
        // Each instance spans eight registers. Keep the three layer indices
        // in range, straddle the box boundary and sweep the atlas footprint.
        for (size_t id = 0; id < 512; ++id) {
            const size_t base = id * 32;
            const float size = 0.125f + random.unit() * 0.3f;
            values[base + 12] = size;
            values[base + 13] = -size * 0.3f;
            values[base + 15] = index % 4 == 2 ? 0.5f : 0.0f;
            values[base + 16] = size * 0.3f;
            values[base + 17] = size;
            values[base + 22] = 0.1f;
            values[base + 23] = 0.15f;
            values[base + 24] = random.unit() * 0.72f;
            values[base + 25] = random.unit() * 0.72f;
            values[base + 26] = values[base + 27] = 1.0f / float(4 << (index % 7));
            for (size_t axis = 0; axis < 3; ++axis) {
                set_uint(base + 28 + axis, static_cast<uint32_t>((id + index + axis) % 6));
            }
            set_uint(base + 31, static_cast<uint32_t>(random.next()));
        }
        return;
    }
    if (binding.profile == ConstantProfile::voxel_chunk) {
        set_voxel_chunk(values, index);
        return;
    }
    if (binding.profile == ConstantProfile::voxel_materials) {
        for (size_t id = 0; id < 60; ++id) {
            // Each surface occupies 17 registers. Alternate planar/wall
            // projections and ordinary textures/palette interpolation.
            const size_t base = id * 17 * 4;
            set_uint(base, uint32_t(id + index / 4) % 4);
            for (size_t layer = 1; layer <= 5; ++layer) {
                set_uint(base + layer, uint32_t(id + layer + index) % 6);
            }
            float* surface = values + base;
            surface[6] = 0.02f + 0.5f * random.unit();
            surface[7] = 0.1f + 3.0f * random.unit();
            surface[8] = random.unit();
            surface[9] = random.unit();
            surface[10] = random.unit() + 0.25f;
            surface[11] = random.unit() + 0.25f;
            surface[12] = random.unit() * 0.3f;
            for (size_t channel : {16u, 17u}) {
                surface[channel] = 0.2f + random.unit() * 0.6f;
                surface[channel + 2] = 1.0f - surface[channel];
            }
            for (size_t c = 20; c < 68; ++c) surface[c] = random.unit();
        }
        return;
    }
    if (binding.profile == ConstantProfile::index) {
        set_uint(0, index % 32);
        return;
    }
    if (binding.profile == ConstantProfile::material_impostor) {
        set_uint(0, index % 2);
        set_uint(1, uint32_t(random.next()));
        return;
    }
    if (binding.profile == ConstantProfile::material_layers) {
        // Distinguish diffuse, ASG and normal layer selection.
        for (size_t i = 0; i < 4; ++i) values[i] = float((index + i) % 6);
        return;
    }
    if (binding.profile == ConstantProfile::particle_techniques) {
        // Eight addressable techniques, six atlas slices, and independent
        // switches for blend mode, mapped normals, unlit color and glow.
        for (uint32_t i = 0; i < 8; ++i) {
            uint32_t flags = (index + i) % 6;
            flags |= (index & 3u) << 20;
            if (index & 4u) flags |= 0x00800000u;
            if (index & 8u) flags |= 0x08000000u;
            if (index & 16u) flags |= 0x10000000u;
            set_uint(i * 4, flags);
            values[i * 4 + 1] = 0.02f + random.unit() * 1.5f;
            uint32_t packed = uint32_t(random.next());
            if (index % 7 == 0) packed &= 0xff00ffffu;
            set_uint(i * 4 + 2, packed);
        }
        return;
    }
    if (binding.profile == ConstantProfile::projection) {
        // Reverse Z, looking down -Z. A perspective projection must set
        // clip.w = -view.z for passes that reproject their own vertices.
        const bool ortho = index % 3 == 0;
        const float near_plane = 0.5f, far_plane = 500.0f;
        const float inverse_range = 1.0f / (far_plane - near_plane);
        const float scale = ortho ? 1.0f : near_plane;
        values[10] = scale * inverse_range;
        values[11] = ortho ? 0.0f : -1.0f;
        values[14] = far_plane * values[10];
        values[15] = ortho ? 1.0f : 0.0f;
        values[49 * 4] = near_plane;
        values[50 * 4 + 2] = inverse_range;
        values[50 * 4 + 3] = far_plane - near_plane;
        values[53 * 4 + 2] = values[53 * 4 + 3] = 1.0f;
        values[59 * 4] = float(options.height) * 0.5f;
        values[59 * 4 + 1] = float(options.width) / float(options.height);
        values[59 * 4 + 2] = random.unit() - 0.5f;
        if (index % 2) {
            for (size_t reg : {8u, 12u}) {
                float* matrix = values + reg * 4;
                matrix[0] = matrix[10] = 0.8f;
                matrix[2] = reg == 8 ? 0.6f : -0.6f;
                matrix[8] = -matrix[2];
            }
        }
        return;
    }
    if (binding.profile == ConstantProfile::main_light_cluster) {
        // A single voxel makes the complete 33-word light list addressable.
        set_uint(0, 1);
        values[3] = 0.0f;
        values[10] = index % 16 == 15 ? 0.25f : 10000.0f;
        values[11] = index % 16 == 15 ? 0.25f : 10000.0f;
        values[15] = 0.01f;
        values[16] = values[17] = values[18] = 1.0f;
        values[20] = float(options.width);
        values[21] = float(options.height);
        values[24] = 1.0f / float(options.width);
        values[25] = 1.0f / float(options.height);
        return;
    }
    if (binding.profile == ConstantProfile::main_light_lights) {
        // The extra lights use a different combination mode from light zero.
        // Slot 32 also forces the outer loop to advance to a second word.
        values[1020 * 4 + 2] = -3.0f;
        for (size_t id : {1u, 32u}) {
            std::copy_n(values, 8, values + id * 8);
            values[id * 8 + 4] = random.unit();
            const size_t point = 510 * 4 + id * 8;
            std::copy_n(values + 510 * 4, 8, values + point);
            values[point] = random.unit();
            set_uint(point + 4, 0x3090d000u | ((index + 1u) & 1u));
            const size_t spot = 1020 * 4 + id * 36;
            std::copy_n(values + 1020 * 4, 36, values + spot);
            values[spot + 1] = -random.unit();
            set_uint(spot + 8, 0x55bb2200u | ((index + 1u) & 1u));
        }
        return;
    }
    if (binding.profile != ConstantProfile::material
        && binding.profile != ConstantProfile::material_laser
        && binding.profile != ConstantProfile::material_color) return;

    const size_t count = binding.slot == 12 ? 574 * 4 : 128;
    for (size_t i = 0; i < count; ++i) values[i] = 0.05f + random.unit() * 0.9f;
    if (binding.profile == ConstantProfile::material_color) {
        for (size_t i = 0; i < 4; ++i) set_uint(12 + i, (index + i) % 32);
    } else if (binding.profile == ConstantProfile::material_laser) {
        values[10] = 0.25f + random.unit() * 2.0f;
        values[19] = 1.0f + random.unit() * 3.0f;
        values[28] = 1.0f + random.unit();
        values[29] = 0.3f;
        values[30] = 0.1f;
    } else if (binding.slot == 11) {
        // Place the viewing volume inside two overlapping reflection probes.
        for (size_t i = 0; i < 2; ++i) {
            float* probe = values + i * 40;
            probe[3] = float(i + 1);
            probe[7] = float((index + i) % 2);
            probe[23] = i == 0 ? 1.0f : 0.0f;
            probe[24] = 1.0f;
            for (size_t axis = 0; axis < 3; ++axis) {
                probe[4 + axis] = probe[25 + axis] = 6.0f;
                probe[12 + axis] = probe[32 + axis] = -6.0f;
                probe[16 + axis] = probe[36 + axis] = 6.0f;
            }
        }
    } else if (binding.slot == 12) {
        // Unit directions keep the tight specular lobe bounded. Aim the sun
        // both above and below the horizon to exercise the caustic cutoff.
        for (size_t reg : {0u, 1u, 2u}) {
            float* v = values + reg * 4;
            const float length = std::sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
            for (size_t axis = 0; axis < 3; ++axis) v[axis] /= length;
            if (index % 4 == 2) v[2] = -v[2];
        }
        values[3] = float((index / 2) % 2);
        values[15] = index % 5 == 0 ? 0.0f : random.unit() + 0.5f;
        values[28] = 60.0f * random.unit();
        values[14 * 4] = float(options.width);
        values[14 * 4 + 1] = float(options.height);
        values[14 * 4 + 2] = 1.0f / float(options.width);
        values[14 * 4 + 3] = 1.0f / float(options.height);
        // Cycle through all four cascades and a complete miss. Earlier
        // layers miss on X. At the selected layer, sample both the interior
        // and the fade into the next layer (or out of the last layer).
        const size_t selected = (index / 4) % 5;
        const bool border = (index / 20) % 2 != 0;
        if (index % 7 == 0) values[85 * 4 + 2] = 1.0f;
        for (size_t i = 0; i < 4; ++i) {
            float* matrix = values + (15 + i * 4) * 4;
            std::fill_n(matrix, 16, 0.0f);
            matrix[0] = matrix[5] = matrix[10] = 0.1f / float(i + 1);
            matrix[12] = i < selected ? 2.5f : (i == selected && border ? 0.96f : 0.5f);
            matrix[13] = 0.5f;
            matrix[14] = 0.5f;
            matrix[15] = 1.0f;
            values[43 * 4 + i] = float(i + 1);
        }
    } else if (binding.slot == 3) {
        values[0] = index % 2 ? 0.75f : 0.25f;
    } else if (binding.slot == 13) {
        set_uint(0, index % 3);  // Icon albedo, normal, combined lighting.
    }
}

void add_material_lights(std::vector<uint32_t>& words, uint32_t index) {
    if (index % 8 >= 6) {
        words[0] |= 0x00020202u;
        words[1] = words[9] = words[17] = 3u;
        words[2] = words[10] = words[18] = 1u;
    }
    if (index % 4 != 0) {
        words[0] |= 0x01000000u;
        words[25] = index % 4;  // Fallback, local, then both probes together.
    }
}

void fill_material_texture(
    std::vector<float>& pixels, uint32_t index, uint32_t slot, SplitMix64& random,
    const Options& options) {
    // All channels vary spatially, including alpha and array layers. Also
    // exercise the exact 8-bit neutral scroll value and the cutout boundary.
    for (size_t i = 0; i < pixels.size(); i += 4) {
        for (size_t c = 0; c < 4; ++c) {
            float value = pixels[i + c];
            if (index % 4 == 2 || slot == 12) value = random.unit();
            else value = 0.75f * value + 0.25f * pixels[i + (c + 1) % 4];
            if (options.fixture == "terrain-surface" && slot >= 3) {
                // Unpainted base, one layer, ties, then arbitrary rankings.
                if (index % 8 == 0) value = 0;
                if (index % 8 == 1) value = slot == 4 && c == 3 ? 0.8f : 0;
                if (index % 8 == 3) value = 0.45f;
            }
            pixels[i + c] = value;
        }
        if (index % 8 == 3 && slot == 5) pixels[i] = 128.0f / 255.0f;
        if (index % 8 == 4 && slot == 1) pixels[i] = 0.5f;
    }
}
