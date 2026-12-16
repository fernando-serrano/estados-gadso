"""Watchdog anti-cuelgue por worker.

Algunas llamadas de Playwright (``page.evaluate`` y similares) no tienen timeout: si
SUCAMEC deja la pagina colgada, el worker se queda esperando para siempre y el
coordinador nunca termina (caso real del 15.12.26: workers 2 y 4 sin log durante horas).

El watchdog corre en un hilo del propio worker y mira el avance (registros completados).
Si no hay avance en ``limite_seg`` segundos, mata el/los Chromium de ESTE worker. La
llamada colgada falla con TargetClosedError y la recuperacion de nivel 2 de
``runner._run_single_browser_batch`` reabre el navegador y reanuda desde el pendiente.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from typing import Callable

_NAVEGADORES = ("chrome", "chromium", "headless_shell")


def _procesos_hijos() -> list[tuple[int, int, str]]:
    """(pid, ppid, nombre) de todos los procesos del sistema."""
    if sys.platform == "win32":
        cmd = [
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId) $($_.ParentProcessId) $($_.Name)\" }",
        ]
    else:
        cmd = ["ps", "-eo", "pid=,ppid=,comm="]
    salida = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    procesos = []
    for linea in salida.splitlines():
        partes = linea.split(None, 2)
        if len(partes) == 3 and partes[0].isdigit() and partes[1].isdigit():
            procesos.append((int(partes[0]), int(partes[1]), partes[2].strip().lower()))
    return procesos


def pids_navegador_propios(pid_raiz: int | None = None) -> list[int]:
    """PIDs de navegadores raiz que descienden de este proceso (via el driver de Playwright)."""
    pid_raiz = pid_raiz or os.getpid()
    procesos = _procesos_hijos()
    hijos: dict[int, list[tuple[int, str]]] = {}
    for pid, ppid, nombre in procesos:
        hijos.setdefault(ppid, []).append((pid, nombre))

    encontrados: list[int] = []
    pendientes = [pid_raiz]
    while pendientes:
        actual = pendientes.pop()
        for pid, nombre in hijos.get(actual, []):
            if any(n in nombre for n in _NAVEGADORES):
                encontrados.append(pid)  # el arbol del navegador se mata entero con /T
            else:
                pendientes.append(pid)  # p. ej. node.exe del driver de Playwright
    return encontrados


def matar_navegadores_propios(logger: logging.Logger) -> int:
    pids = pids_navegador_propios()
    for pid in pids:
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
            else:
                os.kill(pid, 9)
        except Exception as exc:  # noqa: BLE001 - el watchdog nunca debe tumbar al worker
            logger.warning("[WATCHDOG] No se pudo cerrar navegador pid=%s: %s", pid, exc)
    return len(pids)


class Watchdog:
    """Hilo que mata el navegador del worker si ``avance()`` no cambia en ``limite_seg``."""

    def __init__(
        self,
        avance: Callable[[], int],
        limite_seg: int,
        logger: logging.Logger,
        intervalo_seg: float = 15.0,
        accion: Callable[[logging.Logger], int] = matar_navegadores_propios,
    ) -> None:
        self._avance = avance
        self._limite = limite_seg
        self._logger = logger
        self._intervalo = intervalo_seg
        self._accion = accion
        self._stop = threading.Event()
        self._ultimo_valor = None
        self._ultimo_cambio = time.monotonic()
        self._hilo: threading.Thread | None = None
        self.disparos = 0

    def latido(self) -> None:
        """Reinicia el contador (p. ej. al abrir una sesion nueva)."""
        self._ultimo_cambio = time.monotonic()

    def revisar(self, ahora: float | None = None) -> bool:
        """Un ciclo de control. Devuelve True si disparo."""
        ahora = time.monotonic() if ahora is None else ahora
        valor = self._avance()
        if valor != self._ultimo_valor:
            self._ultimo_valor = valor
            self._ultimo_cambio = ahora
            return False
        quieto = ahora - self._ultimo_cambio
        if quieto < self._limite:
            return False
        self.disparos += 1
        self._logger.warning(
            "[WATCHDOG] Sin avance hace %ss (completados=%s): cerrando navegador para reanudar",
            int(quieto),
            valor,
        )
        cerrados = self._accion(self._logger)
        self._logger.warning("[WATCHDOG] Navegadores cerrados=%s", cerrados)
        self._ultimo_cambio = ahora
        return True

    def _bucle(self) -> None:
        while not self._stop.wait(self._intervalo):
            try:
                self.revisar()
            except Exception as exc:  # noqa: BLE001
                self._logger.warning("[WATCHDOG] Error en control: %s", exc)

    def __enter__(self) -> "Watchdog":
        if self._limite > 0:
            self._hilo = threading.Thread(target=self._bucle, name="watchdog", daemon=True)
            self._hilo.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._hilo is not None:
            self._hilo.join(timeout=5)
