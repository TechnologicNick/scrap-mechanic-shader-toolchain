// A header bit selects a 32-bit word. Each set bit in that word selects
// one light or probe. The caller supplies the first word after the header.
uint TakeClusterBits(StructuredBuffer<uint> table, uint firstWord, inout uint groups, out uint firstId)
{
    uint word = firstbitlow(groups);
    uint address = firstWord + word;
    groups ^= 1u << word;
    uint bits = table[address];
    firstId = word * 32;
    return bits;
}

uint TakeClusterId(uint firstId, inout uint bits)
{
    uint bit = firstbitlow(bits);
    uint id = firstId + bit;
    bits ^= 1u << bit;
    return id;
}
