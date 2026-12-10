"""Audio glue between Twilio Media Streams (8 kHz G.711 mu-law) and Gemini Live (16 kHz in / 24 kHz out, PCM16)."""

import numpy as np


def _decode_table() -> np.ndarray:
    u = ~np.arange(256, dtype=np.int32) & 0xFF
    exponent, mantissa = (u >> 4) & 7, u & 0x0F
    sample = (((mantissa << 3) + 0x84) << exponent) - 0x84
    return np.where(u & 0x80, -sample, sample).astype(np.int16)


def _encode_table() -> np.ndarray:
    s = np.arange(-32768, 32768, dtype=np.int32)
    sign = np.where(s < 0, 0x80, 0)
    mag = np.minimum(np.abs(s), 32635) + 0x84
    exponent = np.clip(np.floor(np.log2(mag)).astype(np.int32) - 7, 0, 7)
    mantissa = (mag >> (exponent + 3)) & 0x0F
    return (~(sign | (exponent << 4) | mantissa) & 0xFF).astype(np.uint8)


DECODE, ENCODE = _decode_table(), _encode_table()  # 256 and 65536 entries: lookups beat per-sample math


def twilio_to_gemini(mulaw: bytes) -> bytes:
    """8 kHz mu-law -> 16 kHz PCM16 little-endian (linear upsample)."""
    x = DECODE[np.frombuffer(mulaw, dtype=np.uint8)].astype(np.float32)
    up = np.interp(np.arange(len(x) * 2) / 2, np.arange(len(x)), x)
    return up.astype("<i2").tobytes()


def gemini_to_twilio(pcm24k: bytes) -> bytes:
    """24 kHz PCM16 -> 8 kHz mu-law. Averaging each group of 3 samples doubles as a cheap low-pass filter."""
    x = np.frombuffer(pcm24k, dtype="<i2").astype(np.int32)
    x = x[: len(x) // 3 * 3].reshape(-1, 3).mean(axis=1).astype(np.int32)
    return ENCODE[x + 32768].tobytes()
