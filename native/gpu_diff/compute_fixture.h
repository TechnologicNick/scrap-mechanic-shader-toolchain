// Inputs that depend on the result of an earlier dispatch in the frame.
namespace compute_fixture {

void set_uint(float* values, size_t index, uint32_t word) {
    std::memcpy(&values[index], &word, sizeof(word));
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

} // namespace compute_fixture
