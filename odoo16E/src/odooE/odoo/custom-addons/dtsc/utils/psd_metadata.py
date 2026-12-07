import struct


_HEADER = struct.Struct('>4sH6sHIIHH')
_UINT32 = struct.Struct('>I')
_UINT16 = struct.Struct('>H')
_RESOLUTION_INFO = struct.Struct('>iHHiHH')
_INVALID_STRUCTURE = 'PSD 檔案內容不完整或格式無效。'


def _read_section(data, offset):
    start = offset + _UINT32.size
    if start > len(data):
        raise ValueError(_INVALID_STRUCTURE)
    end = start + _UINT32.unpack_from(data, offset)[0]
    if end > len(data):
        raise ValueError(_INVALID_STRUCTURE)
    return start, end


def _read_resolution(data, offset, limit):
    while limit - offset >= 12 and data[offset:offset + 4] == b'8BIM':
        resource_id = _UINT16.unpack_from(data, offset + 4)[0]
        name_length = data[offset + 6]
        size_offset = offset + 6 + ((name_length + 2) & ~1)
        start = size_offset + _UINT32.size
        if start > limit:
            break
        size = _UINT32.unpack_from(data, size_offset)[0]
        offset = start + ((size + 1) & ~1)
        if offset > limit:
            break
        if resource_id == 1005 and size == _RESOLUTION_INFO.size:
            x_ppi, _, _, y_ppi, _, _ = _RESOLUTION_INFO.unpack_from(data, start)
            # Both values are stored in pixels per inch as 16.16 fixed point.
            if x_ppi > 0 and y_ppi > 0:
                return x_ppi / 65536, y_ppi / 65536
    return None


def read_psd_metadata(data, max_pixels):
    """Validate the PSD container and read its canvas dimensions without decoding pixels."""
    if len(data) < _HEADER.size:
        raise ValueError(_INVALID_STRUCTURE)
    signature, version, reserved, channels, height, width, depth, mode = _HEADER.unpack_from(data)
    if signature == b'8BPS' and version == 2:
        raise ValueError('檔案是 PSB 格式，請提供 Photoshop PSD 檔案。')
    if signature != b'8BPS' or version != 1 or any(reserved):
        raise ValueError(_INVALID_STRUCTURE)
    if not (1 <= channels <= 56 and 1 <= width <= 30_000 and 1 <= height <= 30_000):
        raise ValueError(_INVALID_STRUCTURE)
    if depth not in (1, 8, 16, 32) or mode not in (0, 1, 2, 3, 4, 7, 8, 9):
        raise ValueError(_INVALID_STRUCTURE)
    if width * height > max_pixels:
        raise ValueError('PSD 檔案超過 %s 像素上限。' % max_pixels)

    _, color_end = _read_section(data, _HEADER.size)
    resources_start, resources_end = _read_section(data, color_end)
    _, image_start = _read_section(data, resources_end)
    image_bytes = len(data) - image_start - _UINT16.size
    if image_bytes <= 0:
        raise ValueError(_INVALID_STRUCTURE)
    compression = _UINT16.unpack_from(data, image_start)[0]
    if compression == 0 and image_bytes < ((width * depth + 7) // 8) * height * channels:
        raise ValueError(_INVALID_STRUCTURE)
    if compression == 1 and image_bytes <= _UINT16.size * height * channels:
        raise ValueError(_INVALID_STRUCTURE)
    if compression not in (0, 1, 2, 3):
        raise ValueError(_INVALID_STRUCTURE)
    return width, height, _read_resolution(data, resources_start, resources_end)
