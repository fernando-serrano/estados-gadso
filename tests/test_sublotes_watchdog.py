import logging
from dataclasses import dataclass

from src.agents_flow.checkpoint import Checkpoint, partir_en_sublotes
from src.agents_flow.excel_flow import InputRecord, SearchResult
from src.agents_flow.orchestration_flow.runner import _run_por_sublotes
from src.agents_flow.watchdog import Watchdog

LOG = logging.getLogger("test")


@dataclass
class _Settings:
    lote_tamano: int


def _records(n):
    return [InputRecord(row_number=i + 2, nro_documento=f"{40000000 + i}") for i in range(n)]


def _ok(grupo, settings, run_name, sublote):
    return [SearchResult(documento=r.nro_documento, estado="VIGENTE") for r in sublote]


def test_partir_en_sublotes():
    assert [len(s) for s in partir_en_sublotes(list(range(2500)), 1000)] == [1000, 1000, 500]
    assert [len(s) for s in partir_en_sublotes(list(range(800)), 1000)] == [800]
    assert [len(s) for s in partir_en_sublotes(list(range(800)), 0)] == [800]
    assert partir_en_sublotes([], 1000) == []


def test_sublotes_procesa_todo_en_orden(tmp_path):
    recs = _records(2500)
    cp = Checkpoint(tmp_path, "JV", recs, 1000)
    llamadas = []

    def procesar(*a):
        llamadas.append(len(a[3]))
        return _ok(*a)

    res = _run_por_sublotes("JV", _Settings(1000), "run", recs, cp, LOG, procesar=procesar)
    assert llamadas == [1000, 1000, 500]
    assert [r.documento for r in res] == [r.nro_documento for r in recs]


def test_reanuda_desde_disco_tras_caida(tmp_path):
    recs = _records(2500)
    cp = Checkpoint(tmp_path, "JV", recs, 1000)

    def cae_en_el_tercero(g, s, rn, sublote):
        if sublote[0].row_number == recs[2000].row_number:
            raise MemoryError("proceso detenido")
        return _ok(g, s, rn, sublote)

    try:
        _run_por_sublotes("JV", _Settings(1000), "run", recs, cp, LOG, procesar=cae_en_el_tercero)
    except MemoryError:
        pass

    llamadas = []

    def procesar(*a):
        llamadas.append(len(a[3]))
        return _ok(*a)

    cp2 = Checkpoint(tmp_path, "JV", recs, 1000)  # relanzamiento con el mismo Excel
    res = _run_por_sublotes("JV", _Settings(1000), "run2", recs, cp2, LOG, procesar=procesar)
    assert llamadas == [500]  # solo el sub-lote que faltaba
    assert len(res) == 2500
    cp2.limpiar()
    assert not cp2.dir.exists()


def test_sublote_con_worker_error_no_se_guarda(tmp_path):
    recs = _records(1500)
    cp = Checkpoint(tmp_path, "JV", recs, 1000)

    def falla_primero(g, s, rn, sublote):
        estado = "WORKER_ERROR" if sublote[0].row_number == 2 else "VIGENTE"
        return [SearchResult(documento=r.nro_documento, estado=estado) for r in sublote]

    _run_por_sublotes("JV", _Settings(1000), "run", recs, cp, LOG, procesar=falla_primero)
    assert cp.cargar(1, 1000) is None
    assert cp.cargar(2, 500) is not None


def test_otro_excel_no_reusa_avance(tmp_path):
    a = Checkpoint(tmp_path, "JV", _records(10), 1000)
    b = Checkpoint(tmp_path, "JV", _records(11), 1000)
    assert a.dir != b.dir


def test_watchdog_dispara_solo_sin_avance():
    avance = [0]
    disparos = []
    w = Watchdog(lambda: avance[0], limite_seg=300, logger=LOG, accion=lambda lg: disparos.append(1) or 1)
    assert w.revisar(ahora=0) is False        # primera lectura
    assert w.revisar(ahora=200) is False      # quieto, pero bajo el limite
    avance[0] = 5
    assert w.revisar(ahora=250) is False      # hubo avance: reinicia
    assert w.revisar(ahora=500) is False      # 250s quieto
    assert w.revisar(ahora=560) is True       # 310s quieto -> cierra navegador
    assert disparos == [1]
    assert w.revisar(ahora=600) is False      # tras disparar, vuelve a contar


def test_watchdog_latido_reinicia():
    w = Watchdog(lambda: 0, limite_seg=300, logger=LOG, accion=lambda lg: 0)
    w.revisar(ahora=0)
    w._ultimo_cambio = 290.0  # equivalente a latido() en t=290 (sesion nueva)
    assert w.revisar(ahora=400) is False
