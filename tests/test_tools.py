"""Pruebas de las herramientas del agente (no necesitan llave de API).

Cada prueba recalcula las métricas directamente desde el CSV con el módulo
`csv` de la biblioteca estándar, por un camino independiente al de
`credit_risk_agent.tools`, y compara los resultados.
"""

import csv

import pytest

from credit_risk_agent import tools


def _leer_csv():
    with open(tools.DATA_PATH, newline="", encoding="utf-8") as f:
        return [
            {
                "id_credito": fila["id_credito"],
                "segmento": fila["segmento"],
                "ead": float(fila["ead"]),
                "pd": float(fila["pd"]),
                "lgd": float(fila["lgd"]),
                "estatus": fila["estatus"],
            }
            for fila in csv.DictReader(f)
        ]


def test_resumen_cartera():
    cartera = _leer_csv()
    ead = sum(c["ead"] for c in cartera)
    el = sum(c["ead"] * c["pd"] * c["lgd"] for c in cartera)
    vencido = sum(c["ead"] for c in cartera if c["estatus"] == "vencido")
    resumen = tools.resumen_cartera()
    assert resumen["numero_creditos"] == len(cartera) == 24
    assert resumen["ead_total"] == pytest.approx(ead)
    assert resumen["perdida_esperada_total"] == pytest.approx(el)
    assert resumen["pd_ponderada"] == pytest.approx(
        round(sum(c["ead"] * c["pd"] for c in cartera) / ead, 4)
    )
    assert resumen["cartera_vencida"] == pytest.approx(vencido)
    assert resumen["morosidad_pct"] == pytest.approx(round(100 * vencido / ead, 2))
    assert resumen["perdida_esperada_total"] < resumen["ead_total"]


def test_desglose_por_segmento_suma_al_total():
    resumen = tools.resumen_cartera()
    desglose = tools.desglose_por_segmento()
    assert set(desglose) == {"Consumo", "Hipotecario", "PyME", "Tarjeta"}
    assert sum(v["ead_total"] for v in desglose.values()) == pytest.approx(
        resumen["ead_total"]
    )
    assert sum(v["perdida_esperada"] for v in desglose.values()) == pytest.approx(
        resumen["perdida_esperada_total"]
    )
    assert sum(v["numero_creditos"] for v in desglose.values()) == 24


def test_mayores_exposiciones_ordenadas():
    top = tools.mayores_exposiciones(5)["top"]
    assert len(top) == 5
    eads = [c["ead"] for c in top]
    assert eads == sorted(eads, reverse=True)
    assert top[0]["id_credito"] == "P-003"  # la mayor exposición del ejemplo
    assert top[0]["perdida_esperada"] == pytest.approx(
        2_500_000 * 0.06 * 0.45
    )


def test_creditos_vencidos():
    cartera = _leer_csv()
    esperados = [c for c in cartera if c["estatus"] == "vencido"]
    resultado = tools.creditos_vencidos()
    assert resultado["numero_vencidos"] == len(esperados) == 8
    assert resultado["ead_vencida"] == pytest.approx(
        sum(c["ead"] for c in esperados)
    )
    assert resultado["perdida_esperada_vencida"] == pytest.approx(
        sum(c["ead"] * c["pd"] * c["lgd"] for c in esperados)
    )
    assert all(c["ead"] for c in resultado["creditos"])


# ---------------------------------------------------------------------------
# Herramienta 5: calificar_solicitud_credito (API de Java + respaldo local).
# Los valores esperados son los mismos casos del motor de Python y de la API
# de Java, calculados por un camino independiente al de la herramienta.
# ---------------------------------------------------------------------------

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from credit_risk_agent import tools


def _solicitud_ejemplo():
    # Caso A del motor: ingreso 58,000, monto 180,000, 24 meses.
    return {
        "ingreso_mensual_neto": 58000,
        "monto_solicitado": 180000,
        "plazo_meses": 24,
        "deudas_actuales_mensuales": 6500,
        "max_dias_mora_historica": 0,
        "antiguedad_crediticia_meses": 48,
        "estabilidad_laboral_meses": 30,
    }


def test_calificar_respaldo_caso_a(monkeypatch):
    # Sin API (puerto cerrado): el respaldo local da los números del motor.
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    r = tools.calificar_solicitud_credito(**_solicitud_ejemplo())
    assert r["fuente"] == "respaldo_local"
    assert r["score"] == 658
    assert r["probabilidad_default_12m_pct"] == pytest.approx(3.56)
    assert r["ifrs9_stage"] == "STAGE_1_PERFORMING_12M"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(2881.27)
    assert r["decision"] == "APROBADO_CONDICIONADO"
    assert r["cuota_mensual_estimada"] == pytest.approx(10533.35)
    assert r["ratio_dti_pct"] == pytest.approx(29.37)


def test_calificar_respaldo_caso_mora_severa(monkeypatch):
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    r = tools.calificar_solicitud_credito(
        ingreso_mensual_neto=30000,
        monto_solicitado=100000,
        plazo_meses=12,
        deudas_actuales_mensuales=5000,
        max_dias_mora_historica=120,
        antiguedad_crediticia_meses=6,
        estabilidad_laboral_meses=3,
    )
    assert r["fuente"] == "respaldo_local"
    assert r["score"] == 349
    assert r["probabilidad_default_12m_pct"] == pytest.approx(88.59)
    assert r["ifrs9_stage"] == "STAGE_3_DEFAULT"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(45000.0)
    assert r["decision"] == "RECHAZADO"
    assert r["monto_maximo_sugerido"] == pytest.approx(0.0)


def test_calificar_respaldo_aprobacion_automatica(monkeypatch):
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    r = tools.calificar_solicitud_credito(
        ingreso_mensual_neto=120000,
        monto_solicitado=150000,
        plazo_meses=24,
        deudas_actuales_mensuales=5000,
        max_dias_mora_historica=0,
        antiguedad_crediticia_meses=60,
        estabilidad_laboral_meses=36,
    )
    assert r["fuente"] == "respaldo_local"
    assert r["score"] == 689
    assert r["decision"] == "APROBADO_AUTOMATICO"


def test_calificar_rechaza_entrada_invalida(monkeypatch):
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    with pytest.raises(ValueError, match="ingreso_mensual_neto"):
        tools.calificar_solicitud_credito(**{**_solicitud_ejemplo(), "ingreso_mensual_neto": -5})


class _StubApi(BaseHTTPRequestHandler):
    """Imita la API de Java: responde con una calificación fija."""

    def do_POST(self):
        assert self.path == "/api/v1/score"
        length = int(self.headers.get("Content-Length", 0))
        solicitud = json.loads(self.rfile.read(length).decode("utf-8"))
        assert solicitud["ingreso_mensual_neto"] == 58000
        respuesta = {
            "timestamp": "2026-12-03T00:00:00Z",
            "score": 658,
            "probabilidad_default_12m_pct": 3.56,
            "ifrs9_stage": "STAGE_1_PERFORMING_12M",
            "expected_loss_ecl_mxn": 2881.27,
            "decision": "APROBADO_CONDICIONADO",
            "motivo": "Aprobado con ajuste de monto para mantener DTI saludable.",
            "cuota_mensual_estimada": 10533.35,
            "ratio_dti_pct": 29.37,
            "monto_maximo_sugerido": 180000.0,
        }
        body = json.dumps(respuesta).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silencia el stub en la salida de pytest
        pass


def test_calificar_usa_la_api_cuando_responde(monkeypatch):
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), _StubApi)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    try:
        monkeypatch.setattr(
            tools, "SCORING_API_URL", f"http://127.0.0.1:{servidor.server_port}"
        )
        r = tools.calificar_solicitud_credito(**_solicitud_ejemplo())
    finally:
        servidor.shutdown()
        servidor.server_close()
    assert r["fuente"] == "api"
    assert r["score"] == 658
    assert r["decision"] == "APROBADO_CONDICIONADO"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(2881.27)
