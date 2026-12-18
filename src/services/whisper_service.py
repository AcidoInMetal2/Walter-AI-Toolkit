"""
Servicio de transcripción vía Whisper (CLI).
"""
import os
import re
import unicodedata
from pathlib import Path
from typing import Callable
import json
import subprocess

from config.paths import TRANSCRIPTIONS_DIR


# Frases que Whisper "alucina" sobre silencio o música sin voz. No vienen
# del audio real: son residuos de los subtítulos de YouTube con los que se
# entrenó el modelo. Las filtramos del resultado para que no ensucien la
# transcripción. Comparación normalizada (sin may/min, sin signos, sin
# espacios de más), así "¡Suscríbete al canal!" y "suscribete al canal"
# caen en la misma entrada.
FRASES_ALUCINADAS = {
    "subtitulos por la comunidad de amara org",
    "subtitulos realizados por la comunidad de amara org",
    "mas informacion www alimmenta com",
    "gracias por ver el video",
    "gracias por ver el vídeo",
    "suscribete al canal",
    "no te olvides de suscribirte",
    "dale like y suscribete",
    "subscribe",
    "thanks for watching",
    "amara org",
}


def _normalizar(texto: str) -> str:
    """minúsculas, sin acentos, sin signos de puntuación, espacios colapsados."""
    t = texto.lower()
    # Quita acentos/diacríticos: "suscríbete" -> "suscribete", así coincide
    # con las entradas de FRASES_ALUCINADAS (que van sin acento).
    t = "".join(
        c for c in unicodedata.normalize("NFD", t)
        if unicodedata.category(c) != "Mn"
    )
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def _es_basura(texto: str) -> bool:
    """
    True si el texto de un segmento es una alucinación típica de silencio:
    una frase conocida, o una repetición de una sola letra/sílaba corta
    (ej: "i i i i", "la la la") que Whisper genera al loopear.
    """
    norm = _normalizar(texto)
    if not norm:
        return True
    if norm in FRASES_ALUCINADAS:
        return True
    # "i i i i ...", "a a a a ...": todas las palabras iguales y de 1-2
    # caracteres (loop de repetición sobre silencio).
    palabras = norm.split()
    if len(palabras) >= 4 and len(set(palabras)) == 1 and len(palabras[0]) <= 2:
        return True
    return False


class WhisperService:

    def __init__(self, whisper_exe=r'C:\Whisper\venv\Scripts\whisper.exe'):
        self.whisper = Path(whisper_exe)

    def transcribe(
        self,
        audio_file,
        model: str = 'medium',
        language: str = 'Spanish',
        on_line: Callable[[str], None] | None = None,
        output_dir=None,
    ) -> str:
        """
        Ejecuta Whisper sobre el archivo de audio, emitiendo cada línea de
        salida (segmentos transcritos) a través de on_line a medida que
        el proceso las va generando, en vez de esperar a que termine todo.

        `output_dir`: carpeta donde Whisper guarda sus salidas (txt/json/
        srt/etc). Si no se especifica, usa TRANSCRIPTIONS_DIR (default).
        """
        destino = Path(output_dir) if output_dir else TRANSCRIPTIONS_DIR
        destino.mkdir(parents=True, exist_ok=True)

        cmd = [
            str(self.whisper), str(audio_file),
            '--model', model,
            '--language', language,
            '--device', 'cuda',
            '--output_dir', str(destino),
            # Clave contra las alucinaciones en cadena: por defecto Whisper
            # usa el texto anterior como contexto del siguiente tramo. Si el
            # audio arranca con silencio/música y entra en un loop (ej:
            # "Suscríbete al canal" o "i i i i"), ese contexto lo arrastra y
            # NUNCA sale del loop, arruinando el archivo entero aunque luego
            # haya voz real. Con False cada ventana se decodifica
            # independiente, así un arranque malo no contamina el resto.
            '--condition_on_previous_text', 'False',
        ]

        # Forzamos UTF-8 en el proceso HIJO (Whisper). Sin esto, en Windows
        # Whisper escribe su salida en la codificación local (cp1252), que
        # no puede representar emojis ni caracteres no latinos. Cuando el
        # audio arranca con silencio, Whisper suele "alucinar" frases con
        # emojis (ej: "SUSCRÍBETE 🙏"); al intentar imprimir ese emoji en
        # cp1252 lanza UnicodeEncodeError, SALTEA el archivo entero y no
        # genera el .txt. Resultado: transcripción vacía ("no detecta nada")
        # y el traceback en pantalla ("letras incomprensibles"). Con UTF-8
        # Whisper imprime cualquier carácter sin romperse.
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

        proceso = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            bufsize=1,
            env=env,
        )

        lineas_salida = []

        for linea in proceso.stdout:
            linea = linea.rstrip('\r\n')
            if not linea.strip():
                continue
            lineas_salida.append(linea)
            if on_line:
                on_line(linea)

        proceso.wait()

        if proceso.returncode != 0:
            detalle = '\n'.join(lineas_salida[-20:]) or 'Whisper finalizó con error.'
            raise RuntimeError(detalle)

        txt = destino / (Path(audio_file).stem + '.txt')
        if not txt.exists():
            return ''

        # Filtramos línea por línea las alucinaciones de silencio para que no
        # ensucien la transcripción ni lo que después procesa la IA.
        lineas = txt.read_text(encoding='utf-8').splitlines()
        limpias = [ln for ln in lineas if ln.strip() and not _es_basura(ln)]
        return '\n'.join(limpias)

    def leer_segmentos(self, audio_file, output_dir=None) -> list[dict]:
        """
        Lee el .json que Whisper ya deja guardado (--output_format default
        es "all", así que siempre está ahí) y devuelve los segmentos con
        timestamps: [{"start": 0.0, "end": 3.2, "text": "..."}, ...]

        Necesario para poder cruzar el texto con los turnos de la
        diarización (pyannote). `output_dir` debe ser el mismo que se usó
        al transcribir, para encontrar el .json en el lugar correcto.
        """
        destino = Path(output_dir) if output_dir else TRANSCRIPTIONS_DIR
        json_path = destino / (Path(audio_file).stem + '.json')

        if not json_path.exists():
            return []

        data = json.loads(json_path.read_text(encoding='utf-8'))

        return [
            {
                "start": round(s["start"], 3),
                "end": round(s["end"], 3),
                "text": s["text"].strip(),
            }
            for s in data.get("segments", [])
            if not _es_basura(s["text"])
        ]
