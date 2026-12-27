"""Low-latency Windows audio I/O (16 kHz PCM16 in, 24 kHz PCM16 out) with meter, PTT, and echo guard."""
from __future__ import annotations

import queue
import struct
import threading
import time
from typing import Callable

import numpy as np


def compute_rms_level(pcm_bytes: bytes) -> float:
    """Return normalized [0.0..1.0] microphone energy level for PCM16 mono bytes."""
    if len(pcm_bytes) < 2:
        return 0.0
    samples = np.frombuffer(pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)], dtype=np.int16)
    if samples.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
    # Scale comfortably for normal speech (quiet room ~0.01, speech ~0.2-0.9).
    return max(0.0, min(1.0, (rms / 6000.0)))


def should_forward_mic(
    muted: bool,
    push_to_talk: bool,
    ptt_held: bool,
    echo_guard: bool,
    speaker_active: bool,
) -> bool:
    """Decide whether the current captured mic chunk should be sent upstream."""
    if muted:
        return False
    if push_to_talk and not ptt_held:
        return False
    if echo_guard and speaker_active:
        return False
    return True


def fade_out_tail(buf: bytearray, samples: int = 128) -> bytes:
    """Apply a tiny linear fade-out to avoid audible click/pop when interrupting playback."""
    n_bytes = min(len(buf), samples * 2)
    n_bytes -= n_bytes % 2
    if n_bytes < 4:
        return b""
    arr = np.frombuffer(bytes(buf[:n_bytes]), dtype=np.int16).astype(np.float32)
    ramp = np.linspace(1.0, 0.0, arr.size, dtype=np.float32)
    faded = np.clip(arr * ramp, -32768, 32767).astype(np.int16)
    return faded.tobytes()


class AudioIO:
    """Warm sounddevice input/output streams with live meter, mute, PTT, and optional speaker echo guard."""

    def __init__(
        self,
        on_mic_pcm: Callable[[bytes], None],
        on_level: Callable[[float], None] | None = None,
        on_speaking_change: Callable[[bool], None] | None = None,
        in_rate: int = 16000,
        out_rate: int = 24000,
    ):
        self.on_mic_pcm = on_mic_pcm
        self.on_level = on_level or (lambda _lvl: None)
        self.on_speaking_change = on_speaking_change or (lambda _spk: None)
        self.in_rate = in_rate
        self.out_rate = out_rate

        self.muted: bool = False
        self.push_to_talk: bool = False
        self.ptt_held: bool = False
        self.echo_guard: bool = False  # False by default (Headphones mode = full-duplex barge-in)
        self._echo_hangover_s: float = 0.18
        self._last_speaker_audio_at: float = 0.0
        self._speaker_active: bool = False

        self._out_queue: queue.Queue[bytes] = queue.Queue(maxsize=250)
        self._in_stream = None
        self._out_stream = None
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._running = False

    def is_speaker_active(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        if self._speaker_active:
            return True
        return (ts - self._last_speaker_audio_at) < self._echo_hangover_s

    def _set_speaker_active(self, active: bool) -> None:
        if active != self._speaker_active:
            self._speaker_active = active
            if not active:
                self._last_speaker_audio_at = time.monotonic()
            self.on_speaking_change(active)

    def start(self) -> None:
        import sounddevice as sd

        if self._running:
            return
        self._running = True

        def _in_cb(indata, frames, time_info, status):  # noqa: ARG001
            if not self._running:
                return
            pcm = bytes(indata)
            self.on_level(0.0 if self.muted else compute_rms_level(pcm))
            if should_forward_mic(
                muted=self.muted,
                push_to_talk=self.push_to_talk,
                ptt_held=self.ptt_held,
                echo_guard=self.echo_guard,
                speaker_active=self.is_speaker_active(),
            ):
                self.on_mic_pcm(pcm)

        def _out_cb(outdata, frames, time_info, status):  # noqa: ARG001
            needed = frames * 2  # PCM16 mono
            has_audio = False
            with self._lock:
                while len(self._buffer) < needed:
                    try:
                        chunk = self._out_queue.get_nowait()
                        self._buffer.extend(chunk)
                    except queue.Empty:
                        break
                if len(self._buffer) >= needed:
                    outdata[:] = bytes(self._buffer[:needed])
                    del self._buffer[:needed]
                    has_audio = True
                else:
                    take = len(self._buffer)
                    if take > 0:
                        outdata[:take] = bytes(self._buffer)
                        has_audio = True
                    outdata[take:] = b"\x00" * (needed - take)
                    self._buffer.clear()
            if has_audio:
                self._last_speaker_audio_at = time.monotonic()
            self._set_speaker_active(has_audio or not self._out_queue.empty())

        self._in_stream = sd.RawInputStream(
            samplerate=self.in_rate,
            channels=1,
            dtype="int16",
            blocksize=640,  # 40 ms low-latency frames
            callback=_in_cb,
        )
        self._out_stream = sd.RawOutputStream(
            samplerate=self.out_rate,
            channels=1,
            dtype="int16",
            blocksize=960,  # 40 ms playback frames
            callback=_out_cb,
        )
        self._in_stream.start()
        self._out_stream.start()

    def push_audio(self, pcm_bytes: bytes) -> None:
        if not self._running or not pcm_bytes:
            return
        try:
            self._out_queue.put_nowait(pcm_bytes)
            self._last_speaker_audio_at = time.monotonic()
        except queue.Full:
            pass

    def flush_output(self) -> None:
        """Instant barge-in: fade out tail and drop queued audio without tearing down the stream."""
        with self._lock:
            tail = fade_out_tail(self._buffer)
            self._buffer.clear()
            if tail:
                self._buffer.extend(tail)
            while True:
                try:
                    self._out_queue.get_nowait()
                except queue.Empty:
                    break
        self._set_speaker_active(False)

    def stop(self) -> None:
        self._running = False
        self.on_level(0.0)
        self.flush_output()
        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None
