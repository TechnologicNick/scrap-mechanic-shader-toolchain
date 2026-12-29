// Screen-space atmosphere passes look along -Z in view space and use Z-up
// in world space. An identity view matrix hides the entire cloud layer.
bool is_sky_pass(const Options& options) {
    return options.fixture == "sky" || options.fixture == "clouds";
}

void set_sky_projection(float* values, uint32_t index) {
    values[10] = 0.00001f;
    values[11] = -1.0f;
    values[14] = 0.1f;
    values[15] = 0.0f;
    float* view = values + 12 * 4;
    view[5] = view[10] = 0.0f;
    view[6] = 1.0f;
    view[9] = -1.0f;
    view[14] = index % 4 == 2 ? -2.0f : 5.0f;

    // Project the previous cloud volume back into the viewport. Occasionally
    // move the entire volume out of frame to reject history.
    float* previous = values + 44 * 4;
    previous[0] = previous[5] = 0.0003f;
    previous[12] = index % 6 == 5 ? 2.0f : 0.05f;
    values[49 * 4 + 2] = 1.25f;
    values[49 * 4 + 3] = 0.75f;
}

void set_sky_frame(float* values, uint32_t index, const Options& options) {
    SplitMix64 random{options.seed ^ (uint64_t(index) << 32)};
    for (size_t reg : {70u, 77u}) {
        for (size_t i = 0; i < 4; ++i) values[reg * 4 + i] = 0.05f + random.unit() * 0.9f;
    }
    const float sun = index % 3 ? 0.6f : 0.0f;
    const float forward = index % 3 ? 0.8f : 1.0f;
    values[1] = -forward;
    values[2] = -sun;
    values[5] = -sun;
    values[6] = forward;
    values[7] = 0.5f + random.unit();
    values[3 * 4] = 1.0f;
    values[3 * 4 + 1] = 0.95f;
    values[3 * 4 + 2] = 0.9f;
    values[7 * 4 + 1] = random.unit();
    values[7 * 4 + 3] = 0.016f;
    values[8 * 4 + 3] = random.unit();
    values[11 * 4 + 3] = 0.0f;

    float* cloud = values + 78 * 4;
    cloud[0] = 1000.0f + 6000.0f * random.unit();
    cloud[1] = 2000.0f + 4000.0f * random.unit();
    cloud[3] = -2440000.0f; // camera radius 6000, inner shell radius 6200
    cloud[6] = -6000.0f;
    cloud[7] = 0.1f + random.unit() * 0.6f;
    cloud[8] = cloud[0] - 25.0f;
    cloud[9] = cloud[1] + 35.0f;
    cloud[11] = 6000.0f;
    cloud[13] = forward;
    cloud[14] = sun;
    cloud[15] = 35.0f + random.unit() * 80.0f;
    cloud[23] = 5000.0f;
    cloud[24] = random.unit();
    const uint32_t max_x = options.width - 1, max_y = options.height - 1;
    std::memcpy(&cloud[28], &max_x, sizeof(max_x));
    std::memcpy(&cloud[29], &max_y, sizeof(max_y));
    cloud[31] = 0.001f;
    for (int matrix = 0; matrix < 2; ++matrix) {
        float* rotation = cloud + 32 + matrix * 12;
        rotation[0] = rotation[5] = rotation[10] = 1.0f;
    }
}

void fill_cloud_texture(std::vector<float>& pixels, uint32_t index, uint32_t slot) {
    if (slot != 5 && slot != 7) return;
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        float* pixel = pixels.data() + i * 4;
        if (slot == 7) {
            // Reverse Z. Include fully occluded, sparse sky and unobstructed tiles.
            pixel[0] = index % 8 == 0 || (index % 8 == 1 && i % 7 != 0) ? 0.1f : 0.0f;
        } else if (index % 5 == 2) {
            pixel[1] = 0.0f; // invalidate confidence while retaining the response
        } else if (index % 5 == 3) {
            pixel[0] = 0.0f;
        }
    }
}

void set_shaft_projection(float* values, uint32_t index) {
    // Tilt the camera and occasionally move the previous frustum off screen.
    float* view = values + 12 * 4;
    view[5] = view[10] = 0.8f;
    view[6] = 0.6f;
    view[9] = -0.6f;
    float* previous = values + 44 * 4;
    previous[0] = previous[5] = 0.05f;
    previous[12] = index % 4 == 2 ? 2.0f : 0.0f;
    values[56 * 4] = values[56 * 4 + 1] = index % 3 ? 1.0f : 0.75f;
}

void fill_shaft_texture(std::vector<float>& pixels, uint32_t index, const TextureBinding& texture) {
    const uint32_t slot = texture.slot;
    if (slot != 0 && slot != 1 && slot != 5) return;
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        float* pixel = pixels.data() + i * 4;
        if (slot == 0) {
            pixel[0] = 0.25f + 32.0f * pixel[0];
        } else if (slot == 1) {
            const uint32_t x = uint32_t(i % texture.width), y = uint32_t(i / texture.width);
            pixel[0] = float((7 * x + 3 * y + index) % 17) / 16.0f;
        } else if (slot == 5) {
            pixel[0] = 0.3f + 0.4f * pixel[0];
            pixel[1] = 0.3f + 0.4f * pixel[1];
        }
    }
}

void set_composition_constants(float* values, ConstantBinding binding, uint32_t index) {
    if (binding.slot == 5) {
        float* view = values + 12 * 4;
        view[5] = view[10] = 0.6f;
        view[6] = 0.8f;
        view[9] = -0.8f;
        view[14] = float(index % 6) * 3.0f;
        values[49 * 4 + 2] = 1.15f;
        values[49 * 4 + 3] = 0.85f;
        values[50 * 4] = -0.8f;
        values[50 * 4 + 1] = 0.35f;
    } else if (binding.slot == 12) {
        values[0] = values[1] = 0.0f;
        values[2] = -1.0f;
        values[2 * 4 + 2] = index % 6 == 1 ? -0.5f : 0.75f;
        values[3 * 4 + 3] = float(1 + index % 5);
        values[11 * 4 + 3] = index % 6 == 4 ? -100.0f : 1.5f;
        values[12 * 4 + 2] = 8.0f;
        values[12 * 4 + 3] = 0.8f;
    }
}

void fill_composition_texture(std::vector<float>& pixels, uint32_t index, const TextureBinding& texture) {
    const uint32_t slot = texture.slot;
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        const uint32_t x = uint32_t(i % texture.width), y = uint32_t(i / texture.width);
        float* pixel = pixels.data() + i * 4;
        if (slot == 2) {
            // Low three bits select a material. The top profiles suppress reflections.
            pixel[3] = float(((x + index) % 8) + (y % 4 == 0 ? 240 : 0)) / 255.0f;
        } else if (slot == 3) {
            pixel[0] = 0.25f + 32.0f * pixel[0];
        } else if (slot == 7) {
            // A checkerboard distinguishes a rough reflection from the base mip.
            pixel[2] = float((x ^ y ^ index) & 1);
        } else if (slot == 8) {
            pixel[0] = 0.3f + 0.4f * pixel[0];
            pixel[1] = 0.3f + 0.4f * pixel[1];
        }
    }
}
