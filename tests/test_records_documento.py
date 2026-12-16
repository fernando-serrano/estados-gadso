import logging

import pytest
from openpyxl import Workbook

from src.agents_flow.excel_flow.records import load_input_records, normalizar_nro_documento_entrada


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("2898242", "02898242"),
        ("795916", "00795916"),
        ("12345", "00012345"),
        ("41253348", "41253348"),
        ("001234567", "001234567"),
        ("AB12345", "AB12345"),
    ],
)
def test_normalizar_nro_documento_entrada(entrada, esperado):
    assert normalizar_nro_documento_entrada(entrada) == esperado


def test_load_input_records_rellena_dni_numerico_sin_ceros(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["DNI"])
    ws.append([2898242])
    ws.append([41253348])
    ws.append(["795916"])
    path = tmp_path / "entrada.xlsx"
    wb.save(path)

    records = load_input_records(path, logging.getLogger("test"))

    assert [r.nro_documento for r in records] == ["02898242", "41253348", "00795916"]
