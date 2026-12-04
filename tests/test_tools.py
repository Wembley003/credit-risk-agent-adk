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
    assert resumen["numero_creditos"] == len(cartera) == 50000
    assert resumen["ead_total"] == pytest.approx(ead)
    assert resumen["perdida_esperada_total"] == pytest.approx(el)
    assert resumen["pd_ponderada"] == pytest.approx(
        round(sum(c["ead"] * c["pd"] for c in cartera) / ead, 4)
    )
    assert resumen["cartera_vencida"] == pytest.approx(vencido)
    assert resumen["morosidad_pct"] == pytest.approx(round(100 * vencido / ead, 2))
    assert resumen["perdida_esperada_total"] < resumen["ead_total"]
    # Incumplimiento observado: 9,703 de 50,000 préstamos (19.41%).
    incumplidos = [c for c in cartera if c["estatus"] == "incumplido"]
    assert resumen["numero_incumplidos"] == len(incumplidos) == 9703
    assert resumen["ead_incumplida"] == pytest.approx(
        sum(c["ead"] for c in incumplidos)
    )
    assert resumen["tasa_default_pct"] == pytest.approx(
        round(100 * len(incumplidos) / len(cartera), 2)
    )


def test_desglose_por_segmento_suma_al_total():
    resumen = tools.resumen_cartera()
    desglose = tools.desglose_por_segmento()
    assert set(desglose) == {"A", "B", "C", "D", "E", "F", "G"}
    assert sum(v["ead_total"] for v in desglose.values()) == pytest.approx(
        resumen["ead_total"]
    )
    assert sum(v["perdida_esperada"] for v in desglose.values()) == pytest.approx(
        resumen["perdida_esperada_total"]
    )
    assert sum(v["numero_creditos"] for v in desglose.values()) == 50000


def test_mayores_exposiciones_ordenadas():
    cartera = _leer_csv()
    top = tools.mayores_exposiciones(5)["top"]
    assert len(top) == 5
    eads = [c["ead"] for c in top]
    assert eads == sorted(eads, reverse=True)
    # La mayor exposición de LendingClub es $40,000 (tope del producto);
    # el primero en orden del archivo es LC-000709, grado C, incumplido.
    assert top[0]["id_credito"] == "LC-000709"
    assert top[0]["ead"] == pytest.approx(40000.0)
    primero = next(c for c in cartera if c["id_credito"] == "LC-000709")
    assert top[0]["perdida_esperada"] == pytest.approx(
        primero["ead"] * primero["pd"] * primero["lgd"]
    )


def test_creditos_vencidos():
    cartera = _leer_csv()
    esperados = [c for c in cartera if c["estatus"] == "vencido"]
    resultado = tools.creditos_vencidos()
    assert resultado["numero_vencidos"] == len(esperados) == 977
    assert resultado["ead_vencida"] == pytest.approx(
        sum(c["ead"] for c in esperados)
    )
    assert resultado["perdida_esperada_vencida"] == pytest.approx(
        sum(c["ead"] * c["pd"] * c["lgd"] for c in esperados)
    )
    assert all(c["ead"] for c in resultado["creditos"])


# ---------------------------------------------------------------------------
# Herramienta 5: calificar_solicitud_credito (API de Java + respaldo local).
# Los valores esperados son los seis casos de referencia del motor de
# Python y de la API de Java, RECALIBRADOS el 4 dic 2026 sobre
# LendingClub (intercepto -1.8 -> -1.2069; ver _SCORECARD en tools.py y
# scripts/build_lendingclub_sample.py). La API de Java todavía tiene el
# intercepto viejo (commit ac8f8aa): estos son los números nuevos con
# los que el API debe conciliarse cuando adopte la recalibración.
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
    # Sin API (puerto cerrado): el respaldo local da los números del motor
    # recalibrado. El caso A ahora cae en STAGE_2: su PD a 12 meses
    # (6.26%) es 2.09 veces la PD de originación (3%).
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    r = tools.calificar_solicitud_credito(**_solicitud_ejemplo())
    assert r["fuente"] == "respaldo_local"
    assert r["score"] == 623
    assert r["probabilidad_default_12m_pct"] == pytest.approx(6.26)
    assert r["ifrs9_stage"] == "STAGE_2_LIFETIME_SICR"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(9818.83)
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
    assert r["score"] == 315
    assert r["probabilidad_default_12m_pct"] == pytest.approx(93.36)
    assert r["ifrs9_stage"] == "STAGE_3_DEFAULT"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(45000.0)
    assert r["decision"] == "RECHAZADO"
    assert r["monto_maximo_sugerido"] == pytest.approx(0.0)


def test_calificar_respaldo_mejor_perfil_sin_aprobacion_automatica(monkeypatch):
    # El mejor perfil posible (ingreso 120,000, sin mora, 60 meses de
    # historial) ya no alcanza la aprobación automática: con la
    # recalibración el mejor score es 655 y el umbral sigue en 680.
    # El umbral no se mueve porque un score de 680 significa lo mismo
    # que antes (PD 2.44%); lo que cambió es que esta cartera es más
    # riesgosa y ningún perfil llega ahí. El mejor perfil cae en
    # APROBADO_CONDICIONADO.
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
    assert r["score"] == 655
    assert r["probabilidad_default_12m_pct"] == pytest.approx(3.71)
    assert r["ifrs9_stage"] == "STAGE_1_PERFORMING_12M"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(2502.88)
    assert r["decision"] == "APROBADO_CONDICIONADO"


def test_calificar_respaldo_caso_c_perfil_fuerte(monkeypatch):
    # Caso C del motor: perfil fuerte, 689 antes de la recalibración.
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    r = tools.calificar_solicitud_credito(
        ingreso_mensual_neto=90000,
        monto_solicitado=120000,
        plazo_meses=12,
        deudas_actuales_mensuales=2000,
        max_dias_mora_historica=0,
        antiguedad_crediticia_meses=60,
        estabilidad_laboral_meses=48,
    )
    assert r["fuente"] == "respaldo_local"
    assert r["score"] == 655
    assert r["probabilidad_default_12m_pct"] == pytest.approx(3.71)
    assert r["ifrs9_stage"] == "STAGE_1_PERFORMING_12M"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(2002.31)
    assert r["decision"] == "APROBADO_CONDICIONADO"
    assert r["monto_maximo_sugerido"] == pytest.approx(120000.0)


def test_calificar_respaldo_caso_d_sicr(monkeypatch):
    # Caso D del motor: 45 días de mora, PD 50.00% antes, 64.41% ahora.
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    r = tools.calificar_solicitud_credito(
        ingreso_mensual_neto=40000,
        monto_solicitado=200000,
        plazo_meses=36,
        deudas_actuales_mensuales=8000,
        max_dias_mora_historica=45,
        antiguedad_crediticia_meses=24,
        estabilidad_laboral_meses=12,
        lgd_severidad=0.5,
        pd_originacion=0.02,
    )
    assert r["fuente"] == "respaldo_local"
    assert r["score"] == 433
    assert r["probabilidad_default_12m_pct"] == pytest.approx(64.41)
    assert r["ifrs9_stage"] == "STAGE_2_LIFETIME_SICR"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(95491.09)
    assert r["decision"] == "RECHAZADO"


def test_calificar_respaldo_caso_e_revision_manual(monkeypatch):
    # Caso E del motor: perfil medio, 565 antes de la recalibración.
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    r = tools.calificar_solicitud_credito(
        ingreso_mensual_neto=50000,
        monto_solicitado=150000,
        plazo_meses=18,
        deudas_actuales_mensuales=10000,
        max_dias_mora_historica=0,
        antiguedad_crediticia_meses=18,
        estabilidad_laboral_meses=10,
    )
    assert r["fuente"] == "respaldo_local"
    assert r["score"] == 531
    assert r["probabilidad_default_12m_pct"] == pytest.approx(24.84)
    assert r["ifrs9_stage"] == "STAGE_2_LIFETIME_SICR"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(23521.42)
    assert r["decision"] == "REVISION_MANUAL"
    assert r["monto_maximo_sugerido"] == pytest.approx(112500.0)


def test_calificar_respaldo_caso_f_veto_dti(monkeypatch):
    # Caso F del motor: DTI 83.89%, 580 antes de la recalibración.
    # El veto por DTI rechaza sin importar el score.
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    r = tools.calificar_solicitud_credito(
        ingreso_mensual_neto=20000,
        monto_solicitado=150000,
        plazo_meses=24,
        deudas_actuales_mensuales=8000,
        max_dias_mora_historica=0,
        antiguedad_crediticia_meses=48,
        estabilidad_laboral_meses=36,
    )
    assert r["fuente"] == "respaldo_local"
    assert r["score"] == 545
    assert r["ratio_dti_pct"] == pytest.approx(83.89)
    assert r["decision"] == "RECHAZADO"
    assert r["monto_maximo_sugerido"] == pytest.approx(0.0)


def test_calificar_rango_alcanzable_300_a_655(monkeypatch):
    # Con el intercepto recalibrado, el mejor perfil posible llega a
    # 655 (antes 689) y el peor choca con el riel de 300 (antes 311):
    # el desplazamiento de +0.5931 en el logit baja cada score 34.25
    # puntos y el riel corta lo que queda abajo.
    monkeypatch.setattr(tools, "SCORING_API_URL", "http://127.0.0.1:9")
    mejor = tools.calificar_solicitud_credito(
        ingreso_mensual_neto=500000, monto_solicitado=10000, plazo_meses=12,
        deudas_actuales_mensuales=0, max_dias_mora_historica=0,
        antiguedad_crediticia_meses=120, estabilidad_laboral_meses=120,
    )
    peor = tools.calificar_solicitud_credito(
        ingreso_mensual_neto=5000, monto_solicitado=500000, plazo_meses=12,
        deudas_actuales_mensuales=20000, max_dias_mora_historica=365,
        antiguedad_crediticia_meses=0, estabilidad_laboral_meses=0,
    )
    assert mejor["score"] == 655
    assert peor["score"] == 300
    assert 300 <= mejor["score"] <= 850
    assert 300 <= peor["score"] <= 850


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
            "score": 623,
            "probabilidad_default_12m_pct": 6.26,
            "ifrs9_stage": "STAGE_2_LIFETIME_SICR",
            "expected_loss_ecl_mxn": 9818.83,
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
    assert r["score"] == 623
    assert r["probabilidad_default_12m_pct"] == pytest.approx(6.26)
    assert r["ifrs9_stage"] == "STAGE_2_LIFETIME_SICR"
    assert r["decision"] == "APROBADO_CONDICIONADO"
    assert r["expected_loss_ecl_mxn"] == pytest.approx(9818.83)
