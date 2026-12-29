// Inputs that depend on the result of an earlier dispatch in the frame.
namespace compute_fixture {

void set_uint(float* values, size_t index, uint32_t word) {
    std::memcpy(&values[index], &word, sizeof(word));
}

void ocean_constants(float* data, uint32_t index) {
    // Keep the angular frequency real and cover calm and windy spectra.
    const float angle = 0.15f * float(index);
    data[0] = 9.81f;
    data[1] = std::cos(angle);
    data[2] = std::sin(angle);
    data[3] = 2.0f + float(index % 17);
    data[4] = index % 12 == 0 ? 0.0f : 0.02f * float(1 + index % 7);
    data[5] = 24.0f + float(index % 5) * 16.0f;
    data[6] = float(index) * 0.075f;
    data[7] = 0.1f;
    data[8] = 6.28318548f / data[5];
    data[9] = data[5] / 256.0f;
}

uint32_t hdr_dispatches(uint32_t index) {
    return index % 8 == 1 ? 0u : 1u + index % 16;
}

void hdr_feedback(std::vector<uint32_t>& values, SplitMix64& random, uint32_t index) {
    if (values.size() < 8) throw std::runtime_error("HDR feedback needs eight words");
    const auto count = hdr_dispatches(index);
    if (!count) return;
    if (index % 8 == 0) {
        // An over-full accumulator distinguishes the stored saturated target
        // from the unbounded step used for this frame.
        for (size_t i = 0; i < 7; ++i) values[i] = 1u + uint32_t(random.next() % 2048u);
    } else {
        for (size_t i = 0; i < 3; ++i) values[i] = uint32_t(random.next() % (255 * count + 1));
        values[3] = uint32_t(random.next() % (64 * count));
        values[4] = 128 * count + uint32_t(random.next() % (127 * count));
        values[5] = index % 4 == 2 ? count : uint32_t(random.next() % count);
        values[6] = index % 4 == 2 ? 0 : uint32_t(random.next() % (count + 1));
    }
    values[7] = uint32_t(random.next() % 256u);
}

void set_reverse_z(float* values, float near_plane, float far_plane) {
    const float range = far_plane - near_plane;
    values[2 * 4 + 2] = near_plane / range;
    values[3 * 4 + 2] = near_plane * far_plane / range;
    values[49 * 4] = near_plane;
    values[49 * 4 + 1] = far_plane;
    values[50 * 4 + 2] = 1.0f / range;
    values[50 * 4 + 3] = range;
}

void bounds_constants(float* values, ConstantBinding binding, uint32_t index) {
    if (binding.slot == 0) {
        set_uint(values, 0, index % 8);
        return;
    }
    if (binding.slot != 5) return;
    set_reverse_z(values, 0.1f, 128.0f);
    // Rotate the camera about two axes and translate the probe off the origin.
    const float yaw = 0.31f + 0.3f * (index % 13);
    const float pitch = 0.27f + 0.2f * (index % 7);
    const float c = std::cos(yaw), s = std::sin(yaw);
    const float a = std::cos(pitch), b = std::sin(pitch);
    const float camera[16] = {
        c, s, 0, 0, -s*a, c*a, b, 0, s*b, -c*b, a, 0,
        3.5f, -7.25f, float(index % 5) + 1.0f, 1
    };
    std::memcpy(values + 12 * 4, camera, sizeof(camera));
}

void bounds_depth(std::vector<float>& pixels, uint32_t index, const TextureBinding& texture) {
    const float distance = index % 3 == 0 ? 110.0f : 5.0f + float(index % 17);
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        const auto x = uint32_t(i % texture.width), y = uint32_t(i / texture.width);
        const float ramp = float((3 * x + 7 * y + index) % 29) / 28.0f;
        const float depth = distance * (0.25f + 0.75f * ramp);
        const bool empty = index % 8 == 1 || ((x + index) / 8 + y / 16) % 7 == 0;
        pixels[i * 4] = empty ? 0.0f : (0.1f * 128.0f / depth - 0.1f) / 127.9f;
    }
}

bool is_hzb(const Options& options) {
    return options.fixture == "hzb" || options.fixture == "hzb-ortho";
}

void hzb_constants(float* values, ConstantBinding binding, uint32_t index, const Options& options) {
    if (binding.slot == 0) {
        // Odd edges and a different previous viewport exercise independent clamps.
        set_uint(values, 0, options.width - 1 - index % 2);
        set_uint(values, 1, options.height - 1 - (index / 2) % 2);
        set_uint(values, 2, options.width - 1 - index % 7);
        set_uint(values, 3, options.height - 1 - (index / 2) % 5);
    } else if (binding.slot == 5) {
        set_reverse_z(values, 0.1f, 800.0f);
        const bool ortho = options.fixture == "hzb-ortho";
        values[49 * 4 + 2] = ortho ? 8.0f : 1.25f;
        values[49 * 4 + 3] = ortho ? 4.0f : 0.85f;
        values[50 * 4] = 0.4f;
        values[50 * 4 + 1] = -0.5f;
        values[15 * 4] = float(index % 7) - 2.25f;
        values[15 * 4 + 1] = -1.75f;
        values[15 * 4 + 2] = 1.0f;
    } else if (binding.slot == 1) {
        // 2x2 tiles, with four non-linear depth slices.
        set_uint(values, 0, 16);
        set_uint(values, 1, 4);
        set_uint(values, 4, 2);
        set_uint(values, 5, 4);
        values[3] = 0.0f;
        values[3 * 4 + 3] = 1.0f / 128.0f;
        values[4 * 4] = values[4 * 4 + 1] = 2.0f;
        values[4 * 4 + 2] = 4.0f;
        values[6 * 4 + 2] = index % 9 == 0 ? 8.0f : 100.0f;
    } else if (binding.slot == 2) {
        for (uint32_t id = 0; id < 255; ++id) {
            float* spot = values + id * 28;
            spot[0] = 0.1f * float(id % 9);
            spot[1] = -0.2f;
            spot[2] = 1.0f + float(id % 4);
            spot[3] = id == 2 ? 1.0f : 1.0f / 128.0f;
            spot[6] = id == 3 ? 1.0f : -1.0f;
            set_uint(spot, 7, id == 1 ? 0u : 1u);
            spot[8] = id == 4 ? -3.0f : -0.25f * float(index % 5);
            spot[9] = 2.0f;
            // A perspective light with a varying offset from the view ray.
            float* clip = spot + 12;
            clip[0] = 0.75f;
            clip[5] = 1.2f;
            clip[11] = -1.0f;
            clip[12] = 0.5f * float(id % 5);
            clip[13] = -1.25f;
            clip[15] = 5.0f;
        }
    }
}

void hzb_clusters(std::vector<uint32_t>& values, uint32_t index) {
    if (values.size() < 16 * 33) throw std::runtime_error("HZB needs 16 clustered light records");
    std::fill(values.begin(), values.end(), 0u);
    if (index % 8 == 0) return;
    for (uint32_t voxel = 0; voxel < 16; ++voxel) {
        uint32_t* record = values.data() + voxel * 33;
        // Include neighboring mask families and leave some clusters empty.
        if ((voxel + index) % 7 == 0) continue;
        record[0] = 0x01850101u;
        record[1] = record[9] = record[25] = 1;
        record[17] = 0x1fu | (1u << (5 + voxel));
        record[19] = 1u << 7;
        record[24] = 1u << 30; // last valid spot, id 254
    }
}

void hzb_texture(std::vector<float>& pixels, uint32_t index, const TextureBinding& texture,
                 SplitMix64& random, const Options& options) {
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        const auto x = uint32_t(i % texture.width), y = uint32_t(i / texture.width);
        float* p = pixels.data() + i * 4;
        if (texture.slot == 0) {
            const float distance = (x + index) % 17 == 0 ? 640.0f :
                1.25f + float((x / 8 + 4 * (y / 8) + index) % 12) * 8.0f + random.unit();
            p[0] = options.fixture == "hzb-ortho"
                ? 1.0f - (distance - 0.1f) / 799.9f
                : (80.0f / distance - 0.1f) / 799.9f;
        } else if (texture.slot == 1) {
            const float gain = (x / 16 + y / 16 + index) % 3 == 0 ? 0.12f : 0.98f;
            for (int c = 0; c < 3; ++c) p[c] = gain * random.unit();
        } else if (texture.slot == 2) {
            p[0] = (x + y + index) % 3 == 0 ? 1.0f : random.unit();
        }
    }
}

void merge_clusters(std::vector<uint32_t>& values, SplitMix64& random, uint32_t index) {
    // Include empty, dense and intersecting masks. Different slices activate
    // different bits of the same words so an overwrite differs from a union.
    for (size_t base = 0; base + 33 <= values.size(); base += 33) {
        const auto rotation = uint32_t(base / 33 + index) % 16;
        const uint32_t header = index % 8 == 0 ? 0u : index % 8 == 1 ? 0xffffffffu
            : 0x01800180u | (1u << (rotation + 8));
        values[base] = header;
        for (size_t word = 0; word < 32; ++word) {
            values[base + 1 + word] = (header & (1u << word))
                ? 1u << (random.next() % 32) : 0xdeadbeefu;
        }
    }
}

// Grid geometry and packed ranges consumed by the cluster culling dispatch.
// Three depth slices exercise both halves of a range record and its successor.
bool is_cluster_culling(const Options& options) {
    return options.fixture == "cluster-culling" || options.fixture == "cluster-ortho";
}

void culling_constants(float* data, ConstantBinding binding, uint32_t index, const Options& options) {
    constexpr uint32_t points = 255, spots = 510, probes = 1530;
    if (binding.slot == 0) {
        data[2] = 72.0f;
        set_uint(data, 6, points);
        set_uint(data, 7, spots);
        set_uint(data, 8, probes);
        data[12] = 1.0f / options.thread_group[0];
        data[13] = 1.0f / options.thread_group[1];
        data[14] = 1.0f / 3.0f;
        data[19] = 0.5f;
        data[20] = options.fixture == "cluster-ortho" ? 22.0f : 1.25f;
        data[21] = options.fixture == "cluster-ortho" ? 15.0f : 0.85f;
        return;
    }
    if (binding.slot != 1) return;

    for (uint32_t slice = 0; slice < 3; ++slice) {
        if ((slice + index) % 13 == 0) continue;
        uint32_t first = 0, end = 0;
        for (uint32_t family = 0; family < 4; ++family) {
            // Cross a word boundary. Sometimes reuse the same words for
            // different light types so a missing clear leaks into the output.
            const uint32_t word = (slice + index + (index % 3 ? 2 * family : 0)) % 8;
            const uint32_t start = index % 8 == 7 ? 249 : word ? word * 32 - 2 : 0;
            const uint32_t count = (index + slice + family) % 9 == 0 ? 0 : 6;
            first |= start << (8 * family);
            end |= (start + count) << (8 * family);
        }
        set_uint(data, slice * 2, first);
        set_uint(data, slice * 2 + 1, end);
    }

    SplitMix64 random{options.seed ^ (uint64_t(index) << 32)};
    float* records = data + 90 * 4;
    for (uint32_t id = 0; id < 255; ++id) {
        const float z = id % 3 == 0 ? 4.0f : id % 3 == 1 ? 18.0f : 52.0f;
        const float x = 28.0f * (random.unit() - 0.5f);
        const float y = 16.0f * (random.unit() - 0.5f);
        const auto sphere = [&](uint32_t offset, float cx, float cy, float cz, float radius) {
            float* dst = records + 4 * offset;
            dst[0] = cx;
            dst[1] = cy;
            dst[2] = cz;
            dst[3] = radius * radius;
        };
        sphere(id, x, y, z, 2.0f + 6.0f * random.unit());
        sphere(points + id, y, -x, z + 1.0f, 4.0f + 7.0f * random.unit());

        const uint32_t cone = spots + 4 * id;
        sphere(cone, x, y, z + 6.0f, 11.0f);
        sphere(cone + 1, x - 2.0f, y, z - 2.0f, 8.0f);
        float* axis = records + 4 * (cone + 2);
        axis[0] = 0.6f;
        axis[2] = 0.8f;
        axis[4] = 0.8f;
        axis[5] = 0.6f;

        // Three pairs of planes. Keep a distinct offset for each side.
        float* box = records + 4 * (probes + 4 * id);
        box[0] = box[9] = box[14] = 1.0f;
        box[3] = -x - 3.0f;
        box[4] = x - 3.0f;
        box[5] = y - 2.0f;
        box[6] = z - 4.0f;
        box[11] = -y - 2.0f;
        box[15] = -z - 4.0f;
    }
}

} // namespace compute_fixture
