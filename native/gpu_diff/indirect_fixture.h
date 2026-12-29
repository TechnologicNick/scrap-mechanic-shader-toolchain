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

void fill_denoise_texture(std::vector<float>& pixels, uint32_t index, uint32_t slot,
                          const Options& options) {
    if (slot != 1 && slot != 3) return;
    for (size_t i = 0; i < pixels.size() / 4; ++i) {
        const uint32_t x = uint32_t(i % options.width), y = uint32_t(i / options.width);
        if (slot == 1) {
            // A shallow ramp, a discontinuity and a strip at the far plane.
            const float edge = index % 3 && x >= options.width / 2 ? 0.15f : 0.0f;
            const float slope = index % 2 ? 0.00015f : 0.002f;
            pixels[i * 4] = y == 0 && index % 4 == 0
                ? 1.0f : 0.10f + edge + slope * float(x + 2 * y);
        } else {
            pixels[i * 4] = float((x + index) % 9) / 8.0f;
        }
    }
}
