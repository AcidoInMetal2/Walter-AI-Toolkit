"""
Walter AI Toolkit - Configuración
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from config.secrets_store import cargar_secrets

_secrets = cargar_secrets()


@dataclass(slots=True)
class Settings:
    whisper_model: str = "medium"
    language: str = "es"
    overwrite_output: bool = False
    save_log: bool = True
    verbose: bool = True

    # Token de HuggingFace para modelos "gated" (ej: pyannote).
    # Prioridad: 1) config/secrets.local.json (vía pantalla de
    # configuración en la app), 2) variable de entorno HF_TOKEN.
    hf_token: str = field(
        default_factory=lambda: _secrets.get("hf_token") or os.environ.get("HF_TOKEN", "")
    )

    # API key de Gemini (Google AI Studio). Misma prioridad que arriba.
    gemini_api_key: str = field(
        default_factory=lambda: _secrets.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY", "")
    )

    # El nombre de los modelos de Gemini cambia seguido (Google los va
    # renovando cada pocos meses). Si en algún momento este deja de
    # existir, actualizar acá alcanza.
    gemini_model: str = "gemini-3.6-flash"

    # Modelo de respaldo: los modelos recién lanzados suelen tener
    # semanas de saturación (errores 503) hasta que Google escala la
    # capacidad de sus servidores, y a veces los modelos viejos se
    # deprecan para cuentas nuevas de un día para el otro. Si el
    # principal falla, se prueba este; si también falla, LLMService
    # termina preguntándole a la propia API qué modelos tiene
    # disponibles ahora (ver _buscar_modelo_alternativo).
    gemini_model_fallback: str = "gemini-3.5-flash-lite"

    # ----- Ollama (modelos locales) -----
    # La limpieza y el resumen de la transcripción se corren en local con
    # Ollama (más barato/privado, no gasta cuota de Gemini). El análisis y
    # la nota final de clase siguen yendo a Gemini. Requiere tener Ollama
    # corriendo y el modelo descargado:  ollama pull qwen3
    ollama_base_url: str = field(
        default_factory=lambda: os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    )
    ollama_model: str = "qwen3:8b"
    ollama_temperature: float = 0.2
    ollama_timeout: int = 600  # segundos; qwen3 en CPU puede ser lento

    # Carpeta del vault de Obsidian donde se guardan las notas de clase
    # generadas por IA. No es un dato sensible (no es un token), así que
    # va directo acá; si en algún momento cambiás de carpeta, se edita
    # este valor nomás.
    obsidian_vault_dir: Path = field(
        default_factory=lambda: Path(r"E:\TRADER\AlphaPro\Notas IA")
    )

settings = Settings()
