#if PS_SSGI || PS_ULTRA
#define SM_SCREEN_GI 1
#endif

#if PS_SSAO_QUALITY_LOW || PS_SSAO_QUALITY_MEDIUM || PS_SSAO_QUALITY_HIGH
#define SM_INDIRECT_AO 1
#endif

#if PS_REFLECTION || PS_SSS_COUNT > 1 || (PS_SSS_COUNT && !PS_CASCADE)
#define SM_INDIRECT_CLUSTER 1
#endif

#if PS_SSS_COUNT == 1
typedef float ScreenShadows;
#elif PS_SSS_COUNT == 2
typedef float2 ScreenShadows;
#elif PS_SSS_COUNT == 3
typedef float3 ScreenShadows;
#elif PS_SSS_COUNT == 4
typedef float4 ScreenShadows;
#endif
