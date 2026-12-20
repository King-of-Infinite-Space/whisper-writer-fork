import base64
import io
import os
from typing import Any, Dict, List

import numpy as np
import soundfile as sf
from scipy import signal

from config_manager import ConfigManager
from transcription_backend.transcription_backend_base import TranscriptionBackendBase


class GeminiBackend(TranscriptionBackendBase):
    DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
    DEFAULT_MODEL = "gemini-transcribe-1"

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

    def cleanup(self):
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
        self._initialized = False
