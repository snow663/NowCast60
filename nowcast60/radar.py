"""Optional direct NOAA MRMS composite sampling and experimental echo extrapolation."""

import gzip
import io
import math
import os
import re
import struct
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from .common import MIN, MRMS, stamp

PRODUCT = "MergedReflectivityQCComposite_00.50"
STAMP = "%Y%m%d-%H%M%S"
R = 150  # radius of local grid in km
GUIDE = (
    "Experimental frozen-echo projection using three NOAA MRMS composites. "
    "Times describe radar echoes aloft within 3 km, not ground impacts, "
    "hail diameter, gust timing or tornado detection."
)


def decode(blob, valid, site):
    """Read only the validated MRMS 1-km CONUS PNG-packed GRIB2 layout."""
    import numpy as np
    from PIL import Image

    with gzip.GzipFile(fileobj=io.BytesIO(blob)) as f:
        message = f.read(16_000_001)
    if (
        len(message) > 16_000_000
        or message[:4] != b"GRIB"
        or message[6:8] != bytes([209, 2])
        or message[-4:] != b"7777"
        or int.from_bytes(message[8:16]) != len(message)
    ):
        raise ValueError("Invalid MRMS message")
    parts = {}
    pos = 16
    while pos < len(message) - 4:
        size, key = struct.unpack_from(">IB", message, pos)
        if size < 5 or pos + size > len(message) - 4 or key in parts:
            raise ValueError("Unexpected GRIB section")
        parts[key] = message[pos : pos + size]
        pos += size
    y, mo, d, h, m, s = struct.unpack_from(">H5B", parts[1], 12)
    if datetime(y, mo, d, h, m, s, tzinfo=UTC) != valid:
        raise ValueError("Radar timestamp mismatch")
    grid = parts[3]
    if (
        len(grid) != 72
        or grid[12:14] != b"\0\0"
        or grid[71] != 0
        or struct.unpack_from(">II", grid, 30) != (7000, 3500)
        or struct.unpack_from(">II", grid, 46) != (54995000, 230005000)
        or struct.unpack_from(">II", grid, 63) != (10000, 10000)
        or parts[4][9:11] != bytes([10, 0])
        or parts[6][5:] != b"\xff"
        or struct.unpack_from(">IHfhhB", parts[5], 5) != (24500000, 41, -9990.0, 0, 1, 16)
    ):
        raise ValueError("Unsupported composite grid or packing")
    axis = np.arange(-R, R + 1)
    x = np.rint(
        (site["lon"] + 129.995 + axis / (111.195 * math.cos(math.radians(site["lat"])))) * 100
    ).astype(int)
    y = np.rint((54.995 - site["lat"] + axis / 111.195) * 100).astype(int)
    if min(x[0], y[0]) < 0 or x[-1] >= 7000 or y[-1] >= 3500:
        raise ValueError("Outside radar analysis area")
    with Image.open(io.BytesIO(parts[7][5:]), formats=["PNG"]) as img:
        if img.size != (7000, 3500) or img.mode not in ("I;16", "I;16B", "I"):
            raise ValueError("Unexpected MRMS raster")
        subset = img.crop((int(x[0]), int(y[0]), int(x[-1] + 1), int(y[-1] + 1)))
        field = np.asarray(subset)[np.ix_(y - y[0], x - x[0])].astype(float) / 10 - 999
    field[(field < -100) | (field > 100)] = np.nan
    return field


def motion(before, after, minutes):
    """Track regional echo texture, rejecting sparse and weak matches."""
    import numpy as np

    iy, ix = np.ogrid[-R : R + 1, -R : R + 1]
    weights = np.exp(-(iy * iy + ix * ix) / (2 * 58**2))

    def features(a):
        return np.clip(np.nan_to_num(a, nan=-99) - 20, 0, 35) * weights

    a, b = features(before), features(after)
    if min(np.count_nonzero(a), np.count_nonzero(b)) < 80:
        return None
    denom = math.sqrt(float(np.sum(a * a) * np.sum(b * b)))
    if denom < 1:
        return None
    # Only small shifts are inspected, with padding to exclude edge wrap.
    size = (360, 360)
    match = np.fft.irfft2(
        np.fft.rfft2(b, s=size, axes=(0, 1)) * np.conj(np.fft.rfft2(a, s=size, axes=(0, 1))),
        s=size,
        axes=(0, 1),
    )
    k = int(150 * minutes / 60)
    delta = np.arange(-k, k + 1)
    scores = match[np.ix_(delta, delta)] / denom
    j, i = np.unravel_index(np.argmax(scores), scores.shape)
    dy, dx = int(delta[j]), int(delta[i])
    fit = float(scores[j, i])
    if fit < 0.55 or math.hypot(dy, dx) >= k:
        return None
    return dict(
        east_kmh=round(dx * 60 / minutes, 2),
        north_kmh=round(-dy * 60 / minutes, 2),
        similarity=round(fit, 3),
    )


def analyze(frames, now):
    """Frames are oldest first. Preserve disagreement rather than averaging arrivals."""
    import numpy as np

    times = [t for t, _ in frames]
    if len(frames) != 3 or not all(4 * MIN <= b - a <= 9 * MIN for a, b in zip(times, times[1:])):
        raise ValueError("Need three consecutive radar samples 4-9 minutes apart")
    if not 0 * MIN <= now - times[-1] <= 12 * MIN:
        raise ValueError("Stale or future radar")
    current = frames[-1][1]
    age = (now - times[-1]).total_seconds() / 60
    yy, xx = np.mgrid[-3:4, -3:4]
    yy, xx = yy[yy**2 + xx**2 <= 9], xx[yy**2 + xx**2 <= 9]
    local = current[R + yy, R + xx]
    if not np.isfinite(current[R, R]) or np.isfinite(local).mean() < 0.8:
        raise ValueError("Radar coverage missing at point")
    result = dict(
        status="available",
        valid_at=stamp(times[-1]),
        scan_times=list(map(stamp, times)),
        peak_within_3km_dbz=round(float(np.nanmax(local)), 1) if np.nanmax(local) > -99 else None,
        method=GUIDE,
        tracks=[],
        projection="insufficient_texture_or_agreement",
    )
    for (t1, a), (t2, b) in zip(frames, frames[1:]):
        v = motion(a, b, (t2 - t1).total_seconds() / 60)
        if not v:
            return result
        result["tracks"].append(v)
    u, v = result["tracks"]
    if math.hypot(u["east_kmh"] - v["east_kmh"], u["north_kmh"] - v["north_kmh"]) > 35:
        return result
    tracks = []
    for vec in result["tracks"]:
        offsets = (np.arange(61) + age) / 60
        x = R - np.rint(vec["east_kmh"] * offsets).astype(int)
        y = R + np.rint(vec["north_kmh"] * offsets).astype(int)
        if min(x.min(), y.min()) < 3 or max(x.max(), y.max()) > 2 * R - 3:
            return result
        sampled = current[y[:, None] + yy, x[:, None] + xx]
        if (np.isfinite(sampled).mean(axis=1) < 0.8).any():
            return result
        peaks = np.nanmax(sampled, axis=1)
        tracks.append(
            {
                str(thr): next((int(i) for i in np.flatnonzero(peaks >= thr)), None)
                for thr in (25, 40, 50)
            }
        )
    for vec, first in zip(result["tracks"], tracks):
        vec["first_echo_min_by_dbz"] = first
    result["projection"] = "two_motion_estimates"
    return result


def radar(site, now, fetch):
    if os.environ.get("NOWCAST60_RADAR", "auto").lower() in ("off", "0", "false"):
        return {"status": "disabled"}
    try:
        import numpy  # noqa: F401
        import PIL.Image  # noqa: F401
    except ImportError:
        return {"status": "optional_dependency_missing", "reason": "Install the radar extra"}
    hours = sorted({now.strftime("%Y%m%d-%H"), (now - 32 * MIN).strftime("%Y%m%d-%H")})
    files = {}
    for hour in hours:
        prefix = f"CONUS/{PRODUCT}/{hour[:8]}/MRMS_{PRODUCT}_{hour}"
        xml = fetch(MRMS + "?list-type=2&prefix=" + prefix)
        for tail in re.findall(r"<Key>" + re.escape(prefix) + r"(\d{4})\.grib2\.gz</Key>", xml):
            t = datetime.strptime(hour + tail, STAMP).replace(tzinfo=UTC)
            if now - 32 * MIN <= t <= now:
                files[t] = MRMS + prefix + tail + ".grib2.gz"
    if not files or now - max(files) > 12 * MIN:
        raise ValueError("No fresh radar mosaic")
    newest = max(files)
    chosen = sorted(min(files, key=lambda t: abs(t - (newest - n * MIN))) for n in (0, 6, 12))
    if len(set(chosen)) != 3:
        raise ValueError("Insufficient radar history")
    with ThreadPoolExecutor(max_workers=3) as pool:
        blobs = list(pool.map(fetch, [files[t] for t in chosen]))
    try:
        data = analyze([(t, decode(blob, t, site)) for t, blob in zip(chosen, blobs)], now)
    except (SyntaxError, struct.error, RuntimeError, PIL.Image.DecompressionBombError) as e:
        raise ValueError("Cannot decode MRMS data") from e
    data["urls"] = [files[t] for t in chosen]
    return data
