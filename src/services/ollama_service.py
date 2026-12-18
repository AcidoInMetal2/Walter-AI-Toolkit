"""
Servicio de generación de texto vía Ollama (modelos locales, ej: qwen3).

Responsabilidad única: mandarle un prompt + texto a un modelo servido
por Ollama en local y devolver la respuesta. Misma interfaz pública que
LLMService (método `generar`), así se puede usar como reemplazo directo
en la cadena de IA para los pasos que queramos correr en local en vez de
en Gemini (por defecto: limpieza y resumen).

No agrega dependencias nuevas: habla con la API REST de Ollama
(http://localhost:11434) usando `requests`, que ya está disponible.
"""
import re
from typing import Callable

import requests

from config.settings import settings
from src.services.base_service import BaseService

# qwen3 (y otros modelos "de razonamiento") emiten un bloque interno
# <think>...</think> con su cadena de pensamiento antes de la respuesta
# final. Para limpieza/resumen no lo queremos: pedimos think=false a la
# API y, por las dudas, lo removemos también del texto.
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class OllamaService(BaseService):

    def __init__(self):
        self._session: requests.Session | None = None

    def initialize(self) -> None:
        self._session = requests.Session()

    def shutdown(self) -> None:
        if self._session is not None:
            self._session.close()
        self._session = None

    def generar(
        self,
        prompt: str,
        texto: str,
        modelo: str | None = None,
        on_line: Callable[[str], None] | None = None,
        max_reintentos: int = 2,
    ) -> str:
        """
        Manda prompt + texto al modelo de Ollama y devuelve la respuesta
        como string. Firma compatible con LLMService.generar para poder
        intercambiarlos sin tocar al que llama (AIReviewer).

        `modelo` cae por defecto en settings.ollama_model (qwen3).
        `max_reintentos` cubre cortes de red / arranque en frío del
        modelo (Ollama a veces tarda en cargar el modelo la primera vez).
        """
        if self._session is None:
            self.initialize()

        modelo_actual = modelo or settings.ollama_model
        url = f"{settings.ollama_base_url.rstrip('/')}/api/generate"

        payload = {
            "model": modelo_actual,
            "prompt": f"{prompt}\n\n---\n\n{texto}",
            "stream": False,
            # Desactiva el "pensamiento" visible de qwen3: queremos solo
            # el resultado final, no la cadena de razonamiento.
            "think": False,
            "options": {
                "temperature": settings.ollama_temperature,
            },
        }

        ultimo_error: Exception | None = None

        for intento in range(max_reintentos + 1):
            try:
                respuesta = self._session.post(
                    url, json=payload, timeout=settings.ollama_timeout
                )

                # Ollama devuelve 404 si el modelo no está descargado.
                if respuesta.status_code == 404:
                    raise RuntimeError(
                        f"Ollama no tiene el modelo '{modelo_actual}'. "
                        f"Descargalo con:  ollama pull {modelo_actual}"
                    )

                respuesta.raise_for_status()
                data = respuesta.json()
                return self._limpiar(data.get("response", ""))

            except requests.exceptions.ConnectionError as e:
                ultimo_error = e
                if on_line:
                    on_line(
                        f"[IA/local] No se pudo conectar a Ollama en "
                        f"{settings.ollama_base_url}. ¿Está corriendo? "
                        f"(intento {intento + 1}/{max_reintentos + 1})"
                    )
            except requests.exceptions.Timeout as e:
                ultimo_error = e
                if on_line:
                    on_line(
                        f"[IA/local] Timeout esperando a {modelo_actual} "
                        f"(intento {intento + 1}/{max_reintentos + 1})..."
                    )
            except RuntimeError:
                # Modelo no descargado: reintentar no sirve, propagamos ya.
                raise

        raise RuntimeError(
            f"Ollama no respondió tras {max_reintentos + 1} intentos. "
            f"Verificá que el servidor esté activo en {settings.ollama_base_url} "
            f"y que el modelo '{modelo_actual}' esté disponible. "
            f"Error original: {ultimo_error}"
        )

    @staticmethod
    def _limpiar(texto: str) -> str:
        return _THINK_RE.sub("", texto).strip()
