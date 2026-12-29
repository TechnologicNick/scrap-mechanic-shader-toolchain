// Row-major children of a 2x2 block in group memory. A stride of two
// reads four previous reductions, covering a 4x4 block of the original tile.
uint4 TileQuad(uint2 cell, uint width, uint stride)
{
    uint row = cell.y * width;
    uint nextRow = row + stride * width;
    uint nextX = cell.x + stride;
    return uint4(row + cell.x, row + nextX, nextRow + cell.x, nextRow + nextX);
}
