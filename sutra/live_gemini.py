"""Realtime Gemini Live API client (google-genai v1beta) with live captions, greeting, language switch & reconnect."""
from __future__ import annotations

import asyncio
from typing import Callable, Optional

from sutra.agent import EducationalAgent, gemini_tool_declarations
from sutra.config import Settings


def build_greeting_prompt(agent: EducationalAgent) -> str:
    state = agent.get_lesson_state()
    step = state.get("current_step") or {}
    if agent.language == "hi":
        return (
            f"सत्र अभी शुरू हुआ है। एक दोस्त की तरह संक्षिप्त (1-2 छोटे वाक्य) में हिंदी में स्वागत करें, "
            f"बताएँ कि आप Photoshop विंडो देख रहे हैं, और पहला कदम बताएँ: {step.get('instruction', '')}"
        )
    return (
        f"The live session just started. Greet the learner briefly in 1-2 warm spoken sentences, "
        f"confirm you're watching their Photoshop window, and guide Step 1: {step.get('instruction', '')}"
    )


def build_language_switch_prompt(language: str) -> str:
    if language == "hi":
        return (
            "Language switch: From this moment on, reply in warm, natural spoken Hindi "
            "(keeping Photoshop tool names like Healing Brush / Clone Stamp in English). Briefly acknowledge in one short sentence."
        )
    return "Language switch: From this moment on, reply in warm, concise spoken English. Briefly acknowledge in one short sentence."


class GeminiLiveSession:
    """Streams event-triggered Photoshop frames and 16 kHz PCM audio with live transcription & auto-reconnect."""

    def __init__(
        self,
        settings: Settings,
        agent: EducationalAgent,
        on_audio_out: Callable[[bytes], None],
        on_tutor_caption: Callable[[str, bool], None],
        on_user_caption: Callable[[str, bool], None],
        on_interrupted: Callable[[], None],
        on_state: Callable[[str], None],
        on_debug: Callable[[str], None],
        max_reconnects: int = 3,
    ):
        self.settings = settings
        self.agent = agent
        self.on_audio_out = on_audio_out
        self.on_tutor_caption = on_tutor_caption
        self.on_user_caption = on_user_caption
        self.on_interrupted = on_interrupted
        self.on_state = on_state
        self.on_debug = on_debug
        self.max_reconnects = max_reconnects

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._audio_queue: Optional[asyncio.Queue[bytes]] = None
        self._frame_queue: Optional[asyncio.Queue[bytes]] = None
        self._text_queue: Optional[asyncio.Queue[str]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self.connected = False

    def enqueue_audio(self, pcm_bytes: bytes) -> None:
        if self._loop and self._audio_queue and self.connected:
            def _put():
                assert self._audio_queue is not None
                if not self._audio_queue.full():
                    self._audio_queue.put_nowait(pcm_bytes)
            self._loop.call_soon_threadsafe(_put)

    def enqueue_frame(self, jpeg_bytes: bytes) -> None:
        if self._loop and self._frame_queue and self.connected:
            def _put():
                assert self._frame_queue is not None
                if self._frame_queue.full():
                    try:
                        self._frame_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                self._frame_queue.put_nowait(jpeg_bytes)
            self._loop.call_soon_threadsafe(_put)

    def enqueue_text(self, text: str) -> None:
        if self._loop and self._text_queue and self.connected:
            self._loop.call_soon_threadsafe(self._text_queue.put_nowait, text)

    def switch_language(self, language: str) -> None:
        self.enqueue_text(build_language_switch_prompt(language))

    def stop(self) -> None:
        if self._loop and self._stop_event:
            self._loop.call_soon_threadsafe(self._stop_event.set)

    async def run(self) -> None:
        from google import genai
        from google.genai import types

        self._loop = asyncio.get_running_loop()
        self._audio_queue = asyncio.Queue(maxsize=100)
        self._frame_queue = asyncio.Queue(maxsize=2)
        self._text_queue = asyncio.Queue(maxsize=20)
        self._stop_event = asyncio.Event()

        client = genai.Client(
            api_key=self.settings.gemini_api_key.get_secret_value(),
            http_options={"api_version": "v1beta"},
        )

        attempt = 0
        greeted = False
        while not self._stop_event.is_set():
            config = types.LiveConnectConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.settings.gemini_voice_name)
                    )
                ),
                input_audio_transcription=types.AudioTranscriptionConfig(),
                output_audio_transcription=types.AudioTranscriptionConfig(),
                system_instruction=self.agent.system_prompt(),
                tools=gemini_tool_declarations(),
            )
            self.on_state("connecting" if attempt == 0 else "reconnecting")
            self.on_debug(f"Connecting to {self.settings.gemini_live_model} (attempt {attempt + 1})...")
            try:
                async with client.aio.live.connect(model=self.settings.gemini_live_model, config=config) as session:
                    self.connected = True
                    attempt = 0
                    self.on_state("listening")
                    self.on_debug("Gemini Live connected (audio + live captions + 12 tools).")

                    if not greeted:
                        greeted = True
                        await session.send_realtime_input(text=build_greeting_prompt(self.agent))
                        self.on_state("thinking")

                    async def send_audio():
                        assert self._audio_queue is not None and self._stop_event is not None
                        while not self._stop_event.is_set():
                            chunk = await self._audio_queue.get()
                            await session.send_realtime_input(
                                audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
                            )

                    async def send_frames():
                        assert self._frame_queue is not None and self._stop_event is not None
                        while not self._stop_event.is_set():
                            jpeg = await self._frame_queue.get()
                            await session.send_realtime_input(
                                video=types.Blob(data=jpeg, mime_type="image/jpeg")
                            )

                    async def send_text():
                        assert self._text_queue is not None and self._stop_event is not None
                        while not self._stop_event.is_set():
                            msg = await self._text_queue.get()
                            self.on_state("thinking")
                            await session.send_realtime_input(text=msg)

                    async def receive():
                        async for response in session.receive():
                            if self._stop_event and self._stop_event.is_set():
                                break
                            sc = response.server_content
                            if sc:
                                if getattr(sc, "interrupted", False):
                                    self.on_interrupted()
                                    self.on_state("listening")
                                # Live user captions (interim + finalized)
                                interim_in = getattr(sc, "interim_input_transcription", None)
                                if interim_in and getattr(interim_in, "text", None):
                                    self.on_user_caption(interim_in.text, True)
                                final_in = getattr(sc, "input_transcription", None)
                                if final_in and getattr(final_in, "text", None):
                                    self.on_user_caption(final_in.text, False)
                                # Live tutor output captions
                                out_tr = getattr(sc, "output_transcription", None)
                                if out_tr and getattr(out_tr, "text", None):
                                    self.on_tutor_caption(out_tr.text, False)
                                # Audio + optional text fallback
                                if sc.model_turn:
                                    for part in sc.model_turn.parts:
                                        if getattr(part, "text", None):
                                            self.on_tutor_caption(part.text, True)
                                        inline = getattr(part, "inline_data", None)
                                        if inline and getattr(inline, "data", None):
                                            self.on_state("speaking")
                                            self.on_audio_out(inline.data)
                                if getattr(sc, "turn_complete", False):
                                    self.on_state("listening")
                            if response.tool_call:
                                responses = []
                                for fc in response.tool_call.function_calls:
                                    self.on_debug(f"[Tool] {fc.name}({dict(fc.args or {})})")
                                    result = self.agent.execute_tool(fc.name, dict(fc.args or {}))
                                    responses.append(
                                        types.FunctionResponse(name=fc.name, id=fc.id, response={"result": result})
                                    )
                                await session.send_tool_response(function_responses=responses)

                    tasks = [
                        asyncio.create_task(send_audio()),
                        asyncio.create_task(send_frames()),
                        asyncio.create_task(send_text()),
                        asyncio.create_task(receive()),
                    ]
                    stop_wait = asyncio.create_task(self._stop_event.wait())
                    done, pending = await asyncio.wait(tasks + [stop_wait], return_when=asyncio.FIRST_COMPLETED)
                    for p in pending:
                        p.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    for d in done:
                        if d is not stop_wait:
                            exc = d.exception()
                            if exc is not None:
                                raise exc
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                self.on_debug(f"Live connection interrupted: {exc}")
                if self._stop_event.is_set() or attempt >= self.max_reconnects:
                    self.on_state("error")
                    break
                attempt += 1
                self.on_state("reconnecting")
                await asyncio.sleep(min(4.0, 0.8 * (2 ** (attempt - 1))))
            finally:
                self.connected = False

        self.on_state("idle")
        self.on_debug("Gemini Live disconnected.")
