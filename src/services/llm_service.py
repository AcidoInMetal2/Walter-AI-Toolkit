"""
Servicio de generación de texto vía Gemini (Google AI Studio).

Responsabilidad única: mandarle un prompt + texto a Gemini y devolver
la respuesta. No sabe nada de transcripciones, prompts específicos,
ni de Obsidian.
"""
import time
from typing import Callable

from src.services.base_service import BaseService
from config.settings import settings

# Errores del lado de Google que suelen resolverse solos si esperás un
# poco y reintentás (servidor saturado, límite de requests por minuto).
ERRORES_TRANSITORIOS = ("UNAVAILABLE", "503", "RESOURCE_EXHAUSTED", "429")

# El modelo directamente ya no existe / lo deprecaron para esta cuenta.
# Reintentar no sirve de nada acá — hay que pasar al siguiente modelo.
ERRORES_MODELO_NO_DISPONIBLE = ("NOT_FOUND", "404", "no longer available")


class LLMService(BaseService):

    def __init__(self):
        self._client = None

    def initialize(self) -> None:
        from google import genai

        if not settings.gemini_api_key:
            raise RuntimeError(
                "Falta GEMINI_API_KEY. Generá una en https://aistudio.google.com "
                "y configurala en la app (botón 'Configurar API Keys') o como "
                "variable de entorno GEMINI_API_KEY."
            )

        self._client = genai.Client(api_key=settings.gemini_api_key)

    def shutdown(self) -> None:
        self._client = None

    def generar(
        self,
        prompt: str,
        texto: str,
        modelo: str | None = None,
        on_line: Callable[[str], None] | None = None,
        max_reintentos: int = 4,
    ) -> str:
        """
        Manda prompt + texto a Gemini y devuelve la respuesta como string.

        Maneja dos tipos de falla de forma distinta:
        - Saturación (503/429): reintenta el MISMO modelo con espera
          creciente (5s, 15s, 30s, 60s), porque suele resolverse solo.
        - Modelo deprecado/no encontrado (404): no tiene sentido
          reintentar, así que pasa directo al siguiente modelo candidato.

        Orden de candidatos: settings.gemini_model, después
        settings.gemini_model_fallback, y si ambos fallan por saturación,
        como último recurso le pregunta a la propia API qué modelos tiene
        disponibles ahora mismo (esto evita que un nombre de modelo
        hardcodeado quede obsoleto cuando Google reorganiza su catálogo,
        que viene pasando cada pocas semanas).
        """
        if self._client is None:
            self.initialize()

        contenido = f"{prompt}\n\n---\n\n{texto}"

        candidatos = [modelo or settings.gemini_model]
        if settings.gemini_model_fallback and settings.gemini_model_fallback not in candidatos:
            candidatos.append(settings.gemini_model_fallback)

        esperas = [5, 15, 30, 60]
        ultimo_error = None
        ya_probados = set()

        idx = 0
        while idx < len(candidatos):

            modelo_actual = candidatos[idx]
            ya_probados.add(modelo_actual)
            modelo_no_disponible = False

            for intento in range(max_reintentos + 1):
                try:
                    respuesta = self._client.models.generate_content(
                        model=modelo_actual,
                        contents=contenido,
                    )
                    return respuesta.text or ""

                except Exception as e:
                    ultimo_error = e
                    mensaje = str(e)

                    if any(codigo in mensaje for codigo in ERRORES_MODELO_NO_DISPONIBLE):
                        modelo_no_disponible = True
                        break  # no tiene sentido reintentar un modelo que ya no existe

                    es_transitorio = any(codigo in mensaje for codigo in ERRORES_TRANSITORIOS)
                    if not es_transitorio:
                        raise

                    if intento < max_reintentos:
                        espera = esperas[min(intento, len(esperas) - 1)]
                        if on_line:
                            on_line(
                                f"[IA] {modelo_actual} saturado (503/429). Reintentando en {espera}s "
                                f"(intento {intento + 1}/{max_reintentos})..."
                            )
                        time.sleep(espera)

            idx += 1

            if idx < len(candidatos):
                motivo = "ya no está disponible" if modelo_no_disponible else f"sigue saturado tras {max_reintentos} reintentos"
                if on_line:
                    on_line(f"[IA] {modelo_actual} {motivo}. Probando con {candidatos[idx]}...")

            elif not modelo_no_disponible:
                # Se agotaron los candidatos fijos, todos por saturación
                # (no por estar deprecados). Último recurso: preguntarle a
                # la API qué modelos tiene disponibles ahora mismo.
                alternativo = self._buscar_modelo_alternativo(ya_probados)
                if alternativo:
                    if on_line:
                        on_line(f"[IA] Probando con {alternativo} (detectado automáticamente)...")
                    candidatos.append(alternativo)

        raise ultimo_error

    def _buscar_modelo_alternativo(self, ya_probados: set[str]) -> str | None:
        """
        Consulta la lista de modelos disponibles para esta API key y
        devuelve el primero que soporte generateContent, no se haya
        probado ya, y tenga pinta de ser un modelo estable (evita
        "preview"/"exp", que suelen ser los más inestables/saturados).
        """
        try:
            for m in self._client.models.list():
                nombre = m.name.split("/")[-1] if "/" in m.name else m.name

                if nombre in ya_probados:
                    continue

                acciones = getattr(m, "supported_actions", None) or []
                if "generateContent" not in acciones:
                    continue

                if "preview" in nombre or "exp" in nombre:
                    continue

                return nombre
        except Exception:
            pass

        return None
