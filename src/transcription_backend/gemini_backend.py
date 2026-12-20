import base64
import io
import json
import os
import queue
import threading
import time
from typing import Any, Dict, Generator, List, Optional
from urllib.parse import urlencode

import numpy as np
import soundfile as sf
from scipy import signal

from config_manager import ConfigManager
from transcription_backend.transcription_backend_base import TranscriptionBackendBase


class GeminiBackend(TranscriptionBackendBase):
    DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
    DEFAULT_MODEL = "gemini-transcribe-1"
    DEFAULT_LIVE_MODEL = "gemini-transcribe-live-1"
    LIVE_WS_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"

    def __init__(self):
        self.httpx = None
        self.config: Dict[str, Any] = {}
        self.client = None
        self.api_key: str = ""
        self.base_url: str = self.DEFAULT_BASE_URL
        self._initialized = False

    def is_initialized(self) -> bool:
        return self._initialized

    def initialize(self, options: Dict[str, Any]):
        try:
            import httpx
        except ImportError as e:
            raise RuntimeError(
                f"Failed to import required modules: {e}. "
                f"Make sure httpx is installed."
            )

        self.httpx = httpx
        self.config = options or {}
        self.api_key = (
            self.config.get("api_key")
            or os.getenv("GEMINI_API_KEY")
            or os.getenv("GOOGLE_API_KEY")
            or ""
        ).strip()
        self.base_url = (
            self.config.get("base_url") or self.DEFAULT_BASE_URL
        ).rstrip("/")

        if not self.api_key:
            raise RuntimeError(
                "Gemini API key not found. "
                "Please set backend.api_key in config.yaml or set GEMINI_API_KEY in .env / environment."
            )

        try:
            self.client = self.httpx.Client(
                headers={
                    "x-goog-api-key": self.api_key,
                    "Content-Type": "application/json",
                }
            )
            ConfigManager.log_print("Gemini transcription client initialized successfully.")
            self._initialized = True
        except Exception as e:
            raise RuntimeError(f"Failed to initialize Gemini client: {e}")

    def transcribe_complete(
        self,
        audio_data: np.ndarray,
        sample_rate: int = 16000,
        channels: int = 1,
        language: str = "auto",
    ) -> Dict[str, Any]:
        if not self.client:
            return {
                "raw_text": "",
                "language": language,
                "error": "Gemini client not initialized",
            }

        try:
            audio_data = self._prepare_audio_data(audio_data, sample_rate, channels)
        except Exception as e:
            return {
                "raw_text": "",
                "language": language,
                "error": f"Error preparing audio data: {str(e)}",
            }

        if len(audio_data) == 0:
            return {
                "raw_text": "",
                "language": language,
                "error": "",
            }

        byte_io = io.BytesIO()
        sf.write(byte_io, audio_data, 16000, format="wav")
        audio_b64 = base64.b64encode(byte_io.getvalue()).decode("ascii")

        payload = self._build_payload(audio_b64, language)
        endpoint = f"{self.base_url}/v1beta/interactions"
        timeout = float(self.config.get("transcription_timeout", 15.0))

        try:
            response = self.client.post(endpoint, json=payload, timeout=timeout)
            response.raise_for_status()
            data = response.json()

            if data.get("status") == "failed":
                error_detail = data.get("error") or data
                return {
                    "raw_text": "",
                    "language": language,
                    "error": f"Gemini transcription failed: {error_detail}",
                }

            raw_text = self._extract_text(data)
            return {
                "raw_text": raw_text,
                "language": language,
                "error": "",
            }
        except self.httpx.TimeoutException:
            return {
                "raw_text": "",
                "language": language,
                "error": f"Gemini transcription timed out after {timeout} seconds",
            }
        except self.httpx.HTTPStatusError as e:
            detail = self._extract_http_error(e.response)
            return {
                "raw_text": "",
                "language": language,
                "error": f"Gemini API error (HTTP {e.response.status_code}): {detail}",
            }
        except Exception as e:
            return {
                "raw_text": "",
                "language": language,
                "error": f"Gemini transcription failed: {str(e)}",
            }

    def _build_payload(self, audio_b64: str, language: str) -> Dict[str, Any]:
        model = self.config.get("model") or self.DEFAULT_MODEL
        payload: Dict[str, Any] = {
            "model": model,
            "input": [
                {
                    "type": "audio",
                    "mime_type": "audio/wav",
                    "data": audio_b64,
                }
            ],
        }

        transcription_config: Dict[str, Any] = {}

        language_codes = self._parse_csv_option(self.config.get("language_codes"))
        if not language_codes and language and language != "auto":
            language_codes = [language]
        if language_codes:
            transcription_config["language_codes"] = language_codes

        custom_vocabulary = self._parse_csv_option(
            self.config.get("custom_vocabulary")
        )
        if custom_vocabulary:
            transcription_config["custom_vocabulary"] = custom_vocabulary[:1000]

        mode = (self.config.get("mode") or "verbatim").strip().lower()
        if mode == "smart":
            transcription_config["mode"] = "smart"
        elif mode == "verbatim":
            transcription_config["mode"] = {"type": "verbatim"}

        if transcription_config:
            payload["generation_config"] = {
                "transcription_config": transcription_config
            }

        return payload

    @staticmethod
    def _parse_csv_option(value: Any) -> List[str]:
        if not value:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return []

    @staticmethod
    def _extract_text(data: Dict[str, Any]) -> str:
        parts: List[str] = []

        steps = data.get("steps")
        if isinstance(steps, list):
            for step in steps:
                if not isinstance(step, dict):
                    continue
                if step.get("type") == "model_output":
                    for block in step.get("content") or []:
                        if (
                            isinstance(block, dict)
                            and block.get("type") == "text"
                            and isinstance(block.get("text"), str)
                        ):
                            parts.append(block["text"])

        if not parts:
            outputs = data.get("outputs")
            if isinstance(outputs, list):
                for block in outputs:
                    if (
                        isinstance(block, dict)
                        and block.get("type") == "text"
                        and isinstance(block.get("text"), str)
                    ):
                        parts.append(block["text"])

        if not parts and isinstance(data.get("output_text"), str):
            parts.append(data["output_text"])

        return "".join(parts).strip()

    @staticmethod
    def _extract_http_error(response) -> str:
        try:
            body = response.json()
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict):
                    return err.get("message") or str(err)
                if err:
                    return str(err)
            return str(body)
        except Exception:
            return response.text or "Unknown error"

    def _prepare_audio_data(
        self, audio_data: np.ndarray, sample_rate: int, channels: int
    ) -> np.ndarray:
        if len(audio_data) == 0:
            return audio_data

        if sample_rate != 16000 or channels != 1:
            if channels > 1 and audio_data.ndim > 1:
                audio_data = np.mean(audio_data, axis=1)

            if sample_rate != 16000:
                number_of_samples = round(len(audio_data) * 16000 / sample_rate)
                audio_data = signal.resample(audio_data, number_of_samples)

        if audio_data.dtype == np.float32 and np.abs(audio_data).max() <= 1.0:
            pass
        elif audio_data.dtype in (np.float32, np.float64):
            audio_data = np.clip(audio_data.astype(np.float32), -1.0, 1.0)
        elif audio_data.dtype in (np.int16, np.int32):
            audio_data = audio_data.astype(np.float32) / np.iinfo(audio_data.dtype).max
        else:
            raise ValueError(f"Unsupported audio format: {audio_data.dtype}")

        return audio_data

    def get_preferred_streaming_chunk_size(self) -> Optional[int]:
        return 1600

    def _get_live_ws_url(self) -> str:
        ws_base = self.base_url
        if ws_base.startswith("https://"):
            ws_base = "wss://" + ws_base[len("https://") :]
        elif ws_base.startswith("http://"):
            ws_base = "ws://" + ws_base[len("http://") :]
        query = urlencode({"key": self.api_key})
        return f"{ws_base}{self.LIVE_WS_PATH}?{query}"

    def _build_live_setup_message(self, language: str = "auto") -> Dict[str, Any]:
        live_model = (
            self.config.get("live_model") or self.DEFAULT_LIVE_MODEL
        ).strip()
        if not live_model.startswith("models/"):
            live_model = f"models/{live_model}"

        transcription_cfg: Dict[str, Any] = {}
        language_codes = self._parse_csv_option(self.config.get("language_codes"))
        if not language_codes and language and language != "auto":
            language_codes = [language]
        if language_codes:
            transcription_cfg["languageCodes"] = language_codes

        custom_vocabulary = self._parse_csv_option(
            self.config.get("custom_vocabulary")
        )
        if custom_vocabulary:
            transcription_cfg["customVocabulary"] = custom_vocabulary[:1000]

        mode = (self.config.get("mode") or "verbatim").strip().upper()
        if mode in ("VERBATIM", "SMART"):
            transcription_cfg["mode"] = mode

        return {
            "setup": {
                "model": live_model,
                "generationConfig": {
                    "responseModalities": ["TEXT"],
                },
                "realtimeInputConfig": {
                    "automaticActivityDetection": {
                        "disabled": True,
                    }
                },
                "inputAudioTranscription": transcription_cfg,
            }
        }

    def _prepare_pcm16_bytes(
        self, audio_data: np.ndarray, sample_rate: int, channels: int
    ) -> bytes:
        prepared = self._prepare_audio_data(audio_data, sample_rate, channels)
        if len(prepared) == 0:
            return b""
        pcm16 = np.clip(prepared * 32767.0, -32768, 32767).astype("<i2")
        return pcm16.tobytes()

    def process_stream(
        self, audio_queue: queue.Queue, stop_event: threading.Event
    ) -> Generator[Dict[str, Any], None, None]:
        if not self._initialized:
            yield {
                "raw_text": "",
                "language": "auto",
                "error": "Gemini client not initialized",
                "is_utterance_end": True,
            }
            return

        try:
            from websockets.sync.client import connect as ws_connect
        except ImportError as e:
            yield {
                "raw_text": "",
                "language": "auto",
                "error": f"Failed to import websockets: {e}. Install it with `uv pip install websockets`.",
                "is_utterance_end": True,
            }
            while not stop_event.is_set():
                try:
                    if audio_queue.get(timeout=0.1) is None:
                        break
                except queue.Empty:
                    continue
            return

        timeout = float(self.config.get("transcription_timeout", 15.0))
        emit_interim = bool(self.config.get("emit_interim", False))
        mode = (self.config.get("mode") or "verbatim").strip().upper()
        ws_url = self._get_live_ws_url()

        out_queue: queue.Queue = queue.Queue()
        audio_ended = threading.Event()
        turn_done = threading.Event()
        final_parts: List[str] = []
        last_interim = [""]
        recv_error: List[str] = []
        last_language = "auto"

        try:
            with ws_connect(
                ws_url,
                open_timeout=timeout,
                close_timeout=5.0,
                max_size=None,
            ) as ws:
                ws.send(json.dumps(self._build_live_setup_message(last_language)))

                # Wait for setupComplete before streaming audio
                setup_deadline = time.monotonic() + timeout
                while True:
                    remaining = setup_deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Timed out waiting for Gemini Live setupComplete")
                    raw_msg = ws.recv(timeout=remaining)
                    if isinstance(raw_msg, bytes):
                        raw_msg = raw_msg.decode("utf-8", errors="replace")
                    msg = json.loads(raw_msg)
                    if "setupComplete" in msg:
                        break

                ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))

                def receiver():
                    try:
                        while True:
                            try:
                                raw_msg = ws.recv(timeout=0.5)
                            except TimeoutError:
                                if stop_event.is_set() or (
                                    audio_ended.is_set() and turn_done.is_set()
                                ):
                                    break
                                continue

                            if isinstance(raw_msg, bytes):
                                raw_msg = raw_msg.decode("utf-8", errors="replace")
                            msg = json.loads(raw_msg)
                            sc = msg.get("serverContent")
                            if not isinstance(sc, dict):
                                continue

                            interim = sc.get("interimInputTranscription")
                            if isinstance(interim, dict) and isinstance(
                                interim.get("text"), str
                            ):
                                last_interim[0] = interim["text"]
                                if emit_interim:
                                    out_queue.put(
                                        {
                                            "raw_text": last_interim[0],
                                            "language": last_language,
                                            "error": "",
                                            "is_utterance_end": False,
                                        }
                                    )

                            final_tr = sc.get("inputTranscription")
                            if isinstance(final_tr, dict):
                                text = final_tr.get("text") or ""
                                if mode == "SMART":
                                    final_parts[:] = [text]
                                elif text:
                                    final_parts.append(text)

                            if (
                                sc.get("turnComplete")
                                or sc.get("generationComplete")
                            ) and audio_ended.is_set():
                                turn_done.set()
                                break
                    except Exception as e:
                        # Normal closure after turn_done is expected
                        if not turn_done.is_set() and not stop_event.is_set():
                            recv_error.append(str(e))
                        turn_done.set()

                recv_thread = threading.Thread(target=receiver, daemon=True)
                recv_thread.start()

                sent_audio = False
                while not stop_event.is_set():
                    while not out_queue.empty():
                        yield out_queue.get_nowait()

                    try:
                        audio_data = audio_queue.get(timeout=0.05)
                    except queue.Empty:
                        continue

                    if audio_data is None:
                        break

                    last_language = audio_data.get("language", "auto")
                    pcm_bytes = self._prepare_pcm16_bytes(
                        audio_data["audio_chunk"],
                        audio_data.get("sample_rate", 16000),
                        audio_data.get("channels", 1),
                    )
                    if pcm_bytes:
                        ws.send(
                            json.dumps(
                                {
                                    "realtimeInput": {
                                        "audio": {
                                            "data": base64.b64encode(pcm_bytes).decode(
                                                "ascii"
                                            ),
                                            "mimeType": "audio/pcm;rate=16000",
                                        }
                                    }
                                }
                            )
                        )
                        sent_audio = True

                audio_ended.set()
                if sent_audio and not stop_event.is_set():
                    ws.send(json.dumps({"realtimeInput": {"activityEnd": {}}}))

                    deadline = time.monotonic() + timeout
                    while not turn_done.is_set() and not stop_event.is_set():
                        while not out_queue.empty():
                            yield out_queue.get_nowait()
                        if time.monotonic() >= deadline:
                            recv_error.append(
                                f"Gemini Live transcription timed out after {timeout} seconds"
                            )
                            break
                        turn_done.wait(timeout=0.05)

                while not out_queue.empty():
                    yield out_queue.get_nowait()

                turn_done.set()

            recv_thread.join(timeout=2.0)

            if recv_error and not final_parts:
                yield {
                    "raw_text": "",
                    "language": last_language,
                    "error": f"Gemini Live transcription failed: {recv_error[0]}",
                    "is_utterance_end": True,
                }
                return

            final_text = "".join(final_parts).strip()
            if not final_text and last_interim[0]:
                final_text = last_interim[0].strip()

            yield {
                "raw_text": final_text,
                "language": last_language,
                "error": "",
                "is_utterance_end": True,
            }
        except Exception as e:
            yield {
                "raw_text": "",
                "language": last_language,
                "error": f"Gemini Live transcription failed: {str(e)}",
                "is_utterance_end": True,
            }

    def cleanup(self):
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
        self._initialized = False
