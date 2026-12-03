"""PNG container and image-stream validation shared by diagram exports and Product."""

import struct
import zlib


COLOR_MODES = {0: (1, (1, 2, 4, 8, 16)), 2: (3, (8, 16)), 3: (1, (1, 2, 4, 8)),
               4: (2, (8, 16)), 6: (4, (8, 16))}
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
         (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
BLOCK_SIZE = 64 * 1024
CRITICAL_CHUNKS = {b"PLTE", b"IDAT", b"IEND"}


def _image_passes(width, height, bits_per_pixel, interlace):
    for x, y, step_x, step_y in ADAM7 if interlace else ((0, 0, 1, 1),):
        if x < width and y < height:
            columns = (width - x + step_x - 1) // step_x
            rows = (height - y + step_y - 1) // step_y
            yield 1 + (columns * bits_per_pixel + 7) // 8, rows


class _ImageStream:
    def __init__(self, passes):
        self.decoder = zlib.decompressobj()
        self.passes = iter(passes)
        self.stride, self.remaining = 0, 0

    def feed(self, data):
        while True:
            block = self.decoder.decompress(data, BLOCK_SIZE)
            if self.decoder.unused_data or not self._scanlines(block):
                return False
            data = self.decoder.unconsumed_tail
            if not data and len(block) < BLOCK_SIZE:
                return True

    def _scanlines(self, block):
        offset = 0
        while offset < len(block):
            if self.remaining == 0:
                next_pass = next(self.passes, None)
                if next_pass is None:
                    return False
                self.stride, rows = next_pass
                self.remaining = self.stride * rows
            length = min(len(block) - offset, self.remaining)
            first_filter = offset + self.remaining % self.stride
            if max(block[first_filter:offset + length:self.stride], default=0) > 4:
                return False
            self.remaining -= length
            offset += length
        return True

    def complete(self):
        return self.decoder.eof and self.remaining == 0 and next(self.passes, None) is None


def png_file_valid(path):
    """Check chunk integrity and stream valid PNG scanlines without storing pixels."""
    with path.open("rb") as stream:
        if stream.read(16) != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR":
            return False
        header, checksum = stream.read(13), stream.read(4)
        if len(header) != 13 or len(checksum) != 4:
            return False
        width, height, depth, color, compression, filters, interlace = struct.unpack(">IIBBBBB", header)
        channels, depths = COLOR_MODES.get(color, (0, ()))
        if (not (0 < width < 2**31 and 0 < height < 2**31) or depth not in depths or compression or filters
                or interlace not in (0, 1) or zlib.crc32(header, zlib.crc32(b"IHDR")) != int.from_bytes(checksum, "big")):
            return False

        image = _ImageStream(_image_passes(width, height, channels * depth, interlace))
        seen_idat, idat_finished, palette = False, False, False
        while len(prefix := stream.read(8)) == 8:
            length, kind = struct.unpack(">I4s", prefix)
            if (length >= 2**31 or not kind.isalpha() or kind == b"IHDR"
                    or (kind[:1].isupper() and kind not in CRITICAL_CHUNKS)):
                return False
            if kind == b"PLTE":
                entries, remainder = divmod(length, 3)
                if (palette or seen_idat or color in (0, 4) or remainder or not 1 <= entries <= 256
                        or (color == 3 and entries > 1 << depth)):
                    return False
                palette = True
            if kind == b"IDAT":
                if idat_finished or (color == 3 and not palette):
                    return False
                seen_idat = True
            elif seen_idat:
                idat_finished = True
            if kind == b"IEND" and length:
                return False
            checksum = zlib.crc32(kind)
            while length:
                block = stream.read(min(length, BLOCK_SIZE))
                if not block:
                    return False
                checksum = zlib.crc32(block, checksum)
                length -= len(block)
                if kind == b"IDAT":
                    try:
                        if not image.feed(block):
                            return False
                    except zlib.error:
                        return False
            expected = stream.read(4)
            if len(expected) != 4 or checksum != int.from_bytes(expected, "big"):
                return False
            if kind == b"IEND":
                return image.complete() and not stream.read(1)
    return False
