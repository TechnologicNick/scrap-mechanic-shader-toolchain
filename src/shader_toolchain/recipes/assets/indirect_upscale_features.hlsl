#define SM_UPSCALE 1
#if PS_CASCADE
#define SM_CASCADES 1
#endif

// Indirect light and AO share the same texture. When a cascade target is
// bound, the fourth channel is written to its red component as well.
#if PS_AO || (PS_INDIRECT && PS_CASCADE)
#define SM_UPSCALE_AO 1
#endif
#if PS_AO || PS_SSS || PS_INDIRECT
#define SM_UPSCALE_FILTER 1
#endif
#if SM_UPSCALE_AO || (PS_CASCADE && !PS_DISABLE_CASCADE_TEMPORAL)
#define SM_UPSCALE_VISIBILITY 1
#endif
#if SM_UPSCALE_FILTER || SM_UPSCALE_VISIBILITY
#define SM_UPSCALE_HISTORY 1
#endif

struct UpscaledLight
{
    float4 indirectAo;
    float4 shadows;
    float cascade;
    float shininess;
    float blocked;
};
