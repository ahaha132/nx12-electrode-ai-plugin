"""Make a sample STL: two cavity bottoms far apart -> should split into 2."""
import struct


def quad(tris, x, y, z, w, d):
    a, b, c, e = (x, y, z), (x + w, y, z), (x + w, y + d, z), (x, y + d, z)
    tris += [((0, 0, 1), a, b, c), ((0, 0, 1), a, c, e)]


tris = []
quad(tris, 0, 0, -20, 40, 30)      # cavity 1 bottom
quad(tris, 120, 0, -12, 25, 25)    # cavity 2 bottom, far away
with open("sample.stl", "wb") as f:
    f.write(b"sample".ljust(80, b"\0") + struct.pack("<I", len(tris)))
    for n, a, b, c in tris:
        f.write(struct.pack("<12fH", *n, *a, *b, *c, 0))
print("sample.stl written,", len(tris), "triangles")
