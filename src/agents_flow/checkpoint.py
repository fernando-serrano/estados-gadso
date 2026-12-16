"""Avance en disco por sub-lote.

Cada sub-lote terminado (p. ej. 1000 registros) se guarda como JSON en
``data/checkpoints/<grupo>_<huella del Excel>/sublote_NNN.json``. Si el proceso muere
(cuelgue, falta de memoria, cierre de la PC), al relanzar con el MISMO Excel se cargan
los sub-lotes ya hechos y solo se procesa lo que falta. Al terminar la corrida completa
(Excel final generado) la carpeta se borra.

Va fuera de ``lotes/`` a proposito: la limpieza de corridas antiguas borra carpetas ahi.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict
from pathlib import Path

from src.agents_flow.excel_flow import InputRecord, SearchResult


def huella_registros(grupo: str, records: list[InputRecord]) -> str:
    """Identifica la entrada por su contenido (no por nombre/fecha del archivo)."""
    h = hashlib.sha1(grupo.upper().encode())
    for r in records:
        h.update(f"{r.row_number}|{r.nro_documento}\n".encode())
    return h.hexdigest()[:12]


class Checkpoint:
    def __init__(self, base_dir: Path, grupo: str, records: list[InputRecord], tamano: int) -> None:
        self.dir = base_dir / f"{grupo.upper()}_{huella_registros(grupo, records)}"
        self.tamano = tamano

    def _archivo(self, indice: int) -> Path:
        return self.dir / f"sublote_{indice:03d}.json"

    def cargar(self, indice: int, esperados: int) -> list[SearchResult] | None:
        """Resultados guardados del sub-lote, o None si no existe o esta incompleto."""
        path = self._archivo(indice)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            resultados = [SearchResult(**fila) for fila in data["resultados"]]
        except Exception:
            return None
        return resultados if len(resultados) == esperados else None

    def guardar(self, indice: int, resultados: list[SearchResult]) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self._archivo(indice)
        tmp = path.with_suffix(".tmp")
        payload = {"tamano": self.tamano, "resultados": [asdict(r) for r in resultados]}
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)  # escritura atomica: nunca queda un JSON a medias
        return path

    def limpiar(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def partir_en_sublotes(records: list, tamano: int) -> list[list]:
    if tamano <= 0 or len(records) <= tamano:
        return [list(records)] if records else []
    return [records[i : i + tamano] for i in range(0, len(records), tamano)]
