"""Straight BGRA patch compositing independent of Krita and Qt."""

# Shorter than a typical scanline, so even narrow selections get bulk copies.
_BLOCK_PIXELS = 64


def changed_pixels(before, after, width, pixel_size):
    """Crop two packed buffers to their exact byte differences in pixel coordinates."""
    if before == after:
        return None
    stride = width * pixel_size
    if len(before) != len(after) or len(before) % stride:
        raise ValueError("Paint buffers must have identical dimensions and pixel format")
    height = len(before) // stride
    left, top, right, bottom = stride, height, 0, 0
    for y in range(height):
        row = y * stride
        a, b = before[row:row + stride], after[row:row + stride]
        if a == b:
            continue
        top = min(top, y)
        bottom = y + 1
        # Only scan bytes in Python if the row extends an existing edge.
        if a[:left] != b[:left]:
            left = next(i for i in range(left) if a[i] != b[i])
        if a[right:] != b[right:]:
            right = next(i + 1 for i in range(stride - 1, right - 1, -1) if a[i] != b[i])
    left -= left % pixel_size
    right += -right % pixel_size

    def crop(data):
        if left == 0 and right == stride:
            return data[top * stride:bottom * stride]
        return b"".join(data[i + left:i + right] for i in range(top * stride, bottom * stride, stride))

    return (left // pixel_size, top, (right - left) // pixel_size, bottom - top), crop(before), crop(after)


def _blend(old, new, coverage, alpha):
    """Combine equal-sized BGRA byte strings using one coverage byte per pixel."""
    replace = alpha == "replace"
    if coverage is None or coverage.count(255) == len(coverage):
        if replace:
            return new
        result = bytearray(new)
        result[3::4] = old[3::4]
        return bytes(result)
    if old == new or coverage.count(0) == len(coverage):
        return old

    result = bytearray(old)
    # Copy whole pixels without creating two tiny slices for each one.
    # Both views use the same byte order. Never interpret the packed colors.
    pixels = memoryview(result).cast("I")
    incoming = memoryview(new).cast("I")
    for start in range(0, len(coverage), _BLOCK_PIXELS):
        stop = min(start + _BLOCK_PIXELS, len(coverage))
        size = stop - start
        if coverage.count(0, start, stop) == size:
            continue
        first, end = start * 4, stop * 4
        if coverage.count(255, start, stop) == size:
            result[first:end] = new[first:end]
            continue

        # A uniform mask over two flat colors needs just one computation.
        uniform = (coverage.count(coverage[start], start, stop) == size
                   and old.count(old[first:first + 4], first, end) == size
                   and new.count(new[first:first + 4], first, end) == size)
        blend_alpha = replace and (old[first + 3:end:4].count(255) != size
                                   or new[first + 3:end:4].count(255) != size)
        limit = start + 1 if uniform else stop
        for index in range(start, limit):
            weight = coverage[index]
            if not weight:
                continue
            if weight == 255:
                pixels[index] = incoming[index]
                continue
            i = 4 * index
            left, right, total = 255 - weight, weight, 255
            if blend_alpha:
                # Use premultiplied weights but store straight RGB, even
                # when the output alpha rounds down to zero.
                left *= old[i + 3]
                right *= new[i + 3]
                total = left + right
                if not left and right:
                    pixels[index] = incoming[index]
                result[i + 3] = (total + 127) // 255
                if not left or not right:
                    continue
            half = total // 2
            result[i] = (old[i] * left + new[i] * right + half) // total
            result[i + 1] = (old[i + 1] * left + new[i + 1] * right + half) // total
            result[i + 2] = (old[i + 2] * left + new[i + 2] * right + half) // total
        if uniform:
            result[first:end] = result[first:first + 4] * size

    # Fully covered pixels copied all four bytes. Restore alpha in bulk.
    if not replace:
        result[3::4] = old[3::4]
    return bytes(result)
