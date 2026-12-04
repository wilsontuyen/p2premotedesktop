"""Round-trip test for erd_rs.dll via the ctypes bridge.

Creates two synthetic BGR frames, encodes a binary delta with Rust,
decodes it back, and asserts the changed region matches the current frame.
"""
import os
import sys

# Make `core` importable (rust.dev is a sibling of core/).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.rust_dev_bridge import bridge, parse_delta_header  # noqa: E402


def make_frame(fill=(10, 20, 30), rect=None, rect_color=(200, 150, 100)):
    """BGR frame. Optionally paint a small rectangle."""
    W, H = 64, 64
    buf = bytearray()
    for y in range(H):
        for x in range(W):
            if rect and rect[0] <= x < rect[2] and rect[1] <= y < rect[3]:
                buf.extend(rect_color)
            else:
                buf.extend(fill)
    return bytes(buf), W, H


def main():
    if not bridge.load():
        print(f"DLL load failed: {bridge._load_error}")
        sys.exit(1)

    print(f"erd_rs version: {bridge.version()}")

    prev, W, H = make_frame((10, 20, 30))
    curr, _, _ = make_frame((10, 20, 30), rect=(20, 20, 40, 40), rect_color=(200, 150, 100))
    LEN = W * H * 3

    # changed_ratio sanity
    ratio = bridge.changed_ratio(curr, prev)
    expected = (20 * 20) / (W * H)
    print(f"changed_ratio: {ratio:.4f} (expected ~{expected:.4f})")
    assert ratio is not None and abs(ratio - expected) < 0.01, f"ratio mismatch {ratio} vs {expected}"

    # encode delta
    delta = bridge.encode_delta(curr, prev, W, H)
    assert delta is not None, "encode_delta returned None"
    print(f"encoded delta len: {len(delta)} bytes")

    hdr = parse_delta_header(delta)
    assert hdr is not None, "parse_delta_header failed"
    bx, by, bw, bh = hdr
    print(f"bbox: x={bx} y={by} w={bw} h={bh}")
    assert (bx, by, bw, bh) == (20, 20, 20, 20), f"unexpected bbox {(bx, by, bw, bh)}"

    # decode: overlay onto prev full frame
    dec = bridge.decode_delta(delta, prev, W, H)
    assert dec is not None, "decode_delta returned None"
    assert len(dec) == LEN, f"decode returned {len(dec)} bytes, expected {LEN}"

    # Verify: region inside bbox should now match curr; outside should match prev
    errors = 0
    for y in range(H):
        for x in range(W):
            idx = (y * W + x) * 3
            inside = bx <= x < bx + bw and by <= y < by + bh
            exp = curr[idx:idx + 3] if inside else prev[idx:idx + 3]
            got = dec[idx:idx + 3]
            if exp != got:
                errors += 1
                if errors <= 5:
                    print(f"MISMATCH at ({x},{y}): exp={exp} got={got}")
    print(f"total mismatches: {errors}")
    assert errors == 0, f"{errors} mismatches after decode"

    # Identical frames -> empty delta
    empty = bridge.encode_delta(curr, curr, W, H)
    assert empty == b"", f"identical frames should yield empty delta, got {empty!r}"
    print("identical-frame delta correctly empty")

    # ---- Base64 encode/decode round-trip (file transfer chunks) ----
    import os as _os
    import binascii
    random_bytes = _os.urandom(1000)  # arbitrary binary chunk
    enc = bridge.base64_encode(random_bytes)
    assert enc is not None, "base64_encode returned None"
    print(f"base64_encode: {len(random_bytes)} bytes -> {len(enc)} chars")

    dec = bridge.base64_decode(enc)
    assert dec is not None, "base64_decode returned None"
    assert dec == random_bytes, "base64 round-trip mismatch"
    print("base64 round-trip OK")

    # Compare with Python stdlib for sanity
    import base64 as _b64
    assert enc == _b64.b64encode(random_bytes).decode("ascii"), "base64 encode differs from stdlib"
    print("base64 matches Python stdlib")

    print("\nALL TESTS PASSED")


if __name__ == "__main__":
    main()
