"""mu-law codec and resampling round trips."""

import numpy as np

from motodesk import audio


def test_mulaw_round_trip_is_close():
    pcm = (np.sin(np.linspace(0, 40 * np.pi, 2400)) * 12000).astype(np.int16)
    back = audio.DECODE[audio.ENCODE[pcm.astype(np.int32) + 32768]]
    assert np.max(np.abs(back.astype(int) - pcm)) < 12000 * 0.04  # mu-law error stays within a few percent


def test_rates_and_lengths():
    mulaw = audio.ENCODE[np.zeros(160, dtype=np.int32) + 32768].tobytes()  # 20 ms Twilio frame of silence
    assert len(audio.twilio_to_gemini(mulaw)) == 160 * 2 * 2  # 320 samples at 16 kHz, 2 bytes each
    assert len(audio.gemini_to_twilio(b"\x00\x00" * 480)) == 160  # 20 ms at 24 kHz -> 160 mu-law bytes


def test_silence_stays_silent():
    assert set(audio.DECODE[audio.ENCODE[np.array([32768])]]) == {0}
