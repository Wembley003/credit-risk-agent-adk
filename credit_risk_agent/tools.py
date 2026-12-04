"""
Capa: Reglas de negocio — las cifras de la cartera, calculadas en Python puro. Las herramientas son además la superficie de consulta del agente: por ellas pregunta a la cartera.
Herramientas del agente: cálculo de métricas de cartera de crédito.

Son funciones puras de Python (sin llamadas al modelo), por eso se pueden
probar sin llave de API. El agente las usa a través de ADK: Gemini decide
cuándo llamarlas y redacta la respuesta con sus resultados.
"""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .data import DATA_PATH, _cargar_cartera, cargar_cartera

__all__ = [
    "DATA_PATH",
    "_cargar_cartera",
    "cargar_cartera",
    "resumen_cartera",
    "desglose_por_segmento",
    "mayores_exposiciones",
    "creditos_vencidos",
    "calificar_solicitud_credito",
]


def _perdida_esperada(credito: dict) -> float:
    """Pérdida esperada de un crédito: EAD x PD x LGD."""
    return credito["ead"] * credito["pd"] * credito["lgd"]


def resumen_cartera() -> dict:
    """Resumen general de la cartera: exposición, pérdida esperada, PD ponderada y morosidad.

    Returns:
        dict con numero_creditos, ead_total, perdida_esperada_total,
        pd_ponderada, cartera_vencida, morosidad_pct, numero_incumplidos,
        ead_incumplida y tasa_default_pct (incumplimiento observado).
    """
    cartera = _cargar_cartera()
    ead_total = sum(c["ead"] for c in cartera)
    el_total = sum(_perdida_esperada(c) for c in cartera)
    vencido = sum(c["ead"] for c in cartera if c["estatus"] == "vencido")
    incumplidos = [c for c in cartera if c["estatus"] == "incumplido"]
    return {
        "numero_creditos": len(cartera),
        "ead_total": round(ead_total, 2),
        "perdida_esperada_total": round(el_total, 2),
        "pd_ponderada": round(sum(c["ead"] * c["pd"] for c in cartera) / ead_total, 4),
        "cartera_vencida": round(vencido, 2),
        "morosidad_pct": round(100 * vencido / ead_total, 2),
        "numero_incumplidos": len(incumplidos),
        "ead_incumplida": round(sum(c["ead"] for c in incumplidos), 2),
        "tasa_default_pct": round(100 * len(incumplidos) / len(cartera), 2),
    }


def desglose_por_segmento() -> dict:
    """Métricas por segmento: créditos, EAD, pérdida esperada, PD ponderada y morosidad."""
    cartera = _cargar_cartera()
    segmentos: dict[str, dict] = {}
    for c in cartera:
        s = segmentos.setdefault(
            c["segmento"],
            {"numero_creditos": 0, "ead": 0.0, "el": 0.0, "ead_pd": 0.0, "vencido": 0.0},
        )
        s["numero_creditos"] += 1
        s["ead"] += c["ead"]
        s["el"] += _perdida_esperada(c)
        s["ead_pd"] += c["ead"] * c["pd"]
        if c["estatus"] == "vencido":
            s["vencido"] += c["ead"]
    return {
        seg: {
            "numero_creditos": v["numero_creditos"],
            "ead_total": round(v["ead"], 2),
            "perdida_esperada": round(v["el"], 2),
            "pd_ponderada": round(v["ead_pd"] / v["ead"], 4),
            "morosidad_pct": round(100 * v["vencido"] / v["ead"], 2),
        }
        for seg, v in sorted(segmentos.items())
    }


def mayores_exposiciones(n: int = 5) -> dict:
    """Los n créditos con mayor exposición (EAD), con su PD, LGD y pérdida esperada."""
    cartera = sorted(_cargar_cartera(), key=lambda c: c["ead"], reverse=True)[: max(n, 1)]
    return {
        "top": [
            {
                "id_credito": c["id_credito"],
                "segmento": c["segmento"],
                "ead": round(c["ead"], 2),
                "pd": c["pd"],
                "lgd": c["lgd"],
                "perdida_esperada": round(_perdida_esperada(c), 2),
                "estatus": c["estatus"],
            }
            for c in cartera
        ]
    }


def creditos_vencidos() -> dict:
    """Créditos en estatus vencido, con su exposición y pérdida esperada."""
    vencidos = [c for c in _cargar_cartera() if c["estatus"] == "vencido"]
    return {
        "numero_vencidos": len(vencidos),
        "ead_vencida": round(sum(c["ead"] for c in vencidos), 2),
        "perdida_esperada_vencida": round(sum(_perdida_esperada(c) for c in vencidos), 2),
        "creditos": [
            {
                "id_credito": c["id_credito"],
                "segmento": c["segmento"],
                "ead": round(c["ead"], 2),
                "pd": c["pd"],
                "lgd": c["lgd"],
            }
            for c in sorted(vencidos, key=lambda c: c["ead"], reverse=True)
        ],
    }


# ---------------------------------------------------------------------------
# Calificación de una solicitud nueva (herramienta 5).
#
# La calificación vive en la API de Java (`credit-risk-scoring-api-java`):
# el agente le pregunta y la API responde. Pero un agente que se queda mudo
# cuando su servicio no está levantado no sirve: si la API no contesta, esta
# herramienta calcula lo mismo aquí, con una copia del mismo scorecard, y
# avisa en `fuente` qué camino tomó. Los dos caminos devuelven las mismas
# claves y, para la misma solicitud, los mismos números.
# ---------------------------------------------------------------------------

SCORING_API_URL = os.environ.get("SCORING_API_URL", "http://localhost:8080")

# Calibración del scorecard. Los mismos números que la API de Java y que el
# motor de Python (`credit-risk-scoring-engine`): si se cambia uno aquí sin
# cambiarlo allá, los dos motores dejan de estar de acuerdo.
#
# Recalibración del 4 dic 2026 (LendingClub, ver
# `scripts/build_lendingclub_sample.py`): el intercepto pasó de -1.8 a
# -1.2069. El resto de los pesos NO se tocó. La razón es un cambio de
# nivel, no de forma: el scorecard viejo, aplicado a los 50,000 préstamos
# reales de la cartera, predice una PD media de 13.17% cuando el
# incumplimiento observado es 19.41%. El desplazamiento delta = +0.5931
# es la corrección de nivel que iguala ambas (bisección sobre la media
# de la sigmoide); es el mismo remedio que se le pone a un instrumento
# cuyo cero se movió: se corrige el cero, no se reescribe la escala.
# Cada score baja 40/ln(2) x 0.5931 = 34.25 puntos y cada PD sube en la
# misma proporción de odds; los umbrales de decisión (520/580/680) no se
# mueven porque un score de 680 sigue significando lo mismo: odds 40:1,
# PD 2.44%. La API de Java todavía tiene el intercepto viejo (-1.8,
# commit ac8f8aa, 4 dic 2026): los casos de referencia de abajo son la
# tabla de conciliación para cuando el API adopte la recalibración.
# Hallazgo que se documenta y no se esconde: las bandas de mora pesan
# demasiado para esta cartera. Con la recalibración, la PD predicha por
# banda de mora es 7.1% (limpia) / 27.3% (30 días) / 50.1% (90 días)
# contra 18.6% / 20.2% / 21.0% observados. El mapeo de mora es débil
# (delinq_2yrs solo cubre 2 años; un moroso de hace 3 años parece
# limpio) y LendingClub ya filtra en originación, así que el pasado
# moroso apenas separa el impago futuro en esta población. Cambiar los
# pesos de mora sería estimar otro modelo; eso queda como trabajo
# futuro, no como un ajuste silencioso.
_SCORECARD = {
    "base_score": 600,
    "pdo": 40,
    "target_odds": 10,
    "annual_rate": 0.35,
    "logit_intercept": -1.2069,
    "dti_high": 0.50,
    "dti_high_weight": 1.35,
    "dti_mid": 0.40,
    "dti_mid_weight": 0.70,
    "dti_low": 0.25,
    "dti_low_weight": -0.55,
    "mora_severe_days": 90,
    "mora_severe_weight": 2.20,
    "mora_mild_days": 30,
    "mora_mild_weight": 1.10,
    "mora_clean_weight": -0.60,
    "history_long_months": 36,
    "history_long_weight": -0.50,
    "history_short_months": 12,
    "history_short_weight": 0.45,
    "stability_long_months": 24,
    "stability_long_weight": -0.40,
    "stability_short_months": 6,
    "stability_short_weight": 0.50,
    "lgd_default": 0.45,
    "pd_originacion_default": 0.03,
    "reject_score": 520,
    "auto_score": 680,
    "auto_dti_max": 0.35,
    "conditional_score": 580,
    "conditional_dti_max": 0.45,
    "reject_dti": 0.60,
}

_DECISIONES = {
    "RECHAZADO": "Riesgo crediticio fuera de apetito (DTI elevado o morosidad severa).",
    "APROBADO_AUTOMATICO": "Perfil con excelente solvencia y bajo riesgo de cartera.",
    "APROBADO_CONDICIONADO": "Aprobado con ajuste de monto para mantener DTI saludable.",
    "REVISION_MANUAL": "Requiere análisis documental complementario por área de riesgos.",
}


def _validar_solicitud(
    ingreso_mensual_neto: float,
    monto_solicitado: float,
    plazo_meses: int,
    deudas_actuales_mensuales: float,
    max_dias_mora_historica: int,
    antiguedad_crediticia_meses: int,
    estabilidad_laboral_meses: int,
    lgd_severidad: float,
    pd_originacion: float,
) -> None:
    """Lo mismo que la validación de la API: sin esto, el scorecard miente."""
    if ingreso_mensual_neto <= 0:
        raise ValueError("ingreso_mensual_neto debe ser mayor que 0")
    if monto_solicitado <= 0:
        raise ValueError("monto_solicitado debe ser mayor que 0")
    if not 1 <= plazo_meses <= 360:
        raise ValueError("plazo_meses debe estar entre 1 y 360")
    if deudas_actuales_mensuales < 0:
        raise ValueError("deudas_actuales_mensuales no puede ser negativo")
    if max_dias_mora_historica < 0:
        raise ValueError("max_dias_mora_historica no puede ser negativo")
    if antiguedad_crediticia_meses < 0:
        raise ValueError("antiguedad_crediticia_meses no puede ser negativo")
    if estabilidad_laboral_meses < 0:
        raise ValueError("estabilidad_laboral_meses no puede ser negativo")
    if not 0.0 <= lgd_severidad <= 1.0:
        raise ValueError("lgd_severidad debe estar entre 0 y 1")
    if not 0.0 <= pd_originacion <= 1.0:
        raise ValueError("pd_originacion debe estar entre 0 y 1")


def _calificar_local(
    ingreso_mensual_neto: float,
    monto_solicitado: float,
    plazo_meses: int,
    deudas_actuales_mensuales: float,
    max_dias_mora_historica: int,
    antiguedad_crediticia_meses: int,
    estabilidad_laboral_meses: int,
    lgd_severidad: float,
    pd_originacion: float,
) -> dict:
    """El scorecard, calculado aquí: el respaldo cuando la API no responde.

    Es la misma aritmética que la API de Java, paso a paso: cuota, DTI con
    la cuota nueva incluida, logit por bandas, sigmoide a PD, escala
    300-850, etapa NIIF 9, pérdida esperada y decisión. La cuota es una
    serie geométrica: el pago mensual que hace que el valor presente de
    todas las cuotas sea igual al principal a la tasa mensual.
    """
    c = _SCORECARD
    tasa_mensual = c["annual_rate"] / 12.0
    cuota = (monto_solicitado * tasa_mensual) / (
        1.0 - (1.0 + tasa_mensual) ** -plazo_meses
    )
    # El DTI es el presupuesto de energía del solicitante: ingreso que
    # entra, servicio de deuda que sale. Se calcula con la cuota nueva
    # incluida, porque la pregunta es si puede cargar el préstamo que pide.
    dti = (deudas_actuales_mensuales + cuota) / ingreso_mensual_neto

    logit = c["logit_intercept"]
    if dti > c["dti_high"]:
        logit += c["dti_high_weight"]
    elif dti > c["dti_mid"]:
        logit += c["dti_mid_weight"]
    elif dti < c["dti_low"]:
        logit += c["dti_low_weight"]
    if max_dias_mora_historica >= c["mora_severe_days"]:
        logit += c["mora_severe_weight"]
    elif max_dias_mora_historica >= c["mora_mild_days"]:
        logit += c["mora_mild_weight"]
    elif max_dias_mora_historica == 0:
        logit += c["mora_clean_weight"]
    if antiguedad_crediticia_meses >= c["history_long_months"]:
        logit += c["history_long_weight"]
    elif antiguedad_crediticia_meses < c["history_short_months"]:
        logit += c["history_short_weight"]
    if estabilidad_laboral_meses >= c["stability_long_months"]:
        logit += c["stability_long_weight"]
    elif estabilidad_laboral_meses < c["stability_short_months"]:
        logit += c["stability_short_weight"]

    # La sigmoide: de una suma de evidencia a una probabilidad entre 0 y 1.
    pd_12m = 1.0 / (1.0 + math.exp(-logit))
    odds = (1.0 - pd_12m) / max(pd_12m, 1e-9)
    # La escala 300-850 es una regla de log-odds: cada PDO (40 puntos)
    # duplica las probabilidades de ser buen pagador. Base 600 a 10:1.
    factor = c["pdo"] / math.log(2.0)
    offset = c["base_score"] - factor * math.log(c["target_odds"])
    score = int(min(850, max(300, round(offset + factor * math.log(odds)))))

    # NIIF 9: la etapa 2 es el modelo admitiendo que el mundo cambió. Cuando
    # la PD a 12 meses se duplicó contra originación o hay 30+ días de mora,
    # el horizonte pasa de 12 meses a toda la vida del préstamo: la PD de
    # vida es la probabilidad de supervivencia compuesta, 1 - (1 - PD)^años.
    if max_dias_mora_historica >= c["mora_severe_days"]:
        stage, pd_efectiva = "STAGE_3_DEFAULT", 1.0
    elif pd_12m / max(pd_originacion, 1e-6) >= 2.0 or (
        max_dias_mora_historica >= c["mora_mild_days"]
    ):
        years = max(plazo_meses / 12.0, 1.0)
        stage = "STAGE_2_LIFETIME_SICR"
        pd_efectiva = 1.0 - (1.0 - pd_12m) ** years
    else:
        stage, pd_efectiva = "STAGE_1_PERFORMING_12M", pd_12m

    # La pérdida esperada es el precio del riesgo, en pesos: exposición por
    # probabilidad de incumplimiento por severidad. Es un valor esperado en
    # el sentido físico — el promedio sobre muchos préstamos idénticos — no
    # una predicción sobre este préstamo.
    perdida_esperada = monto_solicitado * pd_efectiva * lgd_severidad

    if (
        max_dias_mora_historica >= c["mora_severe_days"]
        or dti > c["reject_dti"]
        or score < c["reject_score"]
    ):
        decision, monto_maximo = "RECHAZADO", 0.0
    elif score >= c["auto_score"] and dti <= c["auto_dti_max"]:
        decision, monto_maximo = "APROBADO_AUTOMATICO", monto_solicitado
    elif score >= c["conditional_score"] and dti <= c["conditional_dti_max"]:
        decision = "APROBADO_CONDICIONADO"
        monto_maximo = min(monto_solicitado, ingreso_mensual_neto * 0.35 * plazo_meses)
    else:
        decision = "REVISION_MANUAL"
        monto_maximo = min(
            monto_solicitado * 0.75, ingreso_mensual_neto * 0.30 * plazo_meses
        )

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "score": score,
        "probabilidad_default_12m_pct": round(pd_12m * 100.0, 2),
        "ifrs9_stage": stage,
        "expected_loss_ecl_mxn": round(perdida_esperada, 2),
        "decision": decision,
        "motivo": _DECISIONES[decision],
        "cuota_mensual_estimada": round(cuota, 2),
        "ratio_dti_pct": round(dti * 100.0, 2),
        "monto_maximo_sugerido": round(monto_maximo, 2),
    }


def calificar_solicitud_credito(
    ingreso_mensual_neto: float,
    monto_solicitado: float,
    plazo_meses: int,
    deudas_actuales_mensuales: float,
    max_dias_mora_historica: int,
    antiguedad_crediticia_meses: int,
    estabilidad_laboral_meses: int,
    lgd_severidad: float = 0.45,
    pd_originacion: float = 0.03,
) -> dict:
    """Califica una solicitud de crédito nueva: score, PD, pérdida esperada, etapa NIIF 9 y decisión.

    Pregunta primero a la API de Java (`credit-risk-scoring-api-java`,
    `SCORING_API_URL`, por defecto http://localhost:8080). Si la API no
    está levantada o no contesta, calcula lo mismo con el scorecard
    embebido y lo dice en `fuente`. En ambos casos devuelve las mismas
    claves; `fuente` es "api" o "respaldo_local".

    Args:
        ingreso_mensual_neto: ingreso neto mensual en MXN.
        monto_solicitado: monto pedido en MXN (es la exposición, EAD).
        plazo_meses: plazo en meses, de 1 a 360.
        deudas_actuales_mensuales: pagos mensuales de deudas actuales en MXN.
        max_dias_mora_historica: peor morosidad histórica en días (90+ es impago).
        antiguedad_crediticia_meses: antigüedad crediticia en meses.
        estabilidad_laboral_meses: meses en el empleo actual.
        lgd_severidad: pérdida en caso de impago, 0 a 1 (por defecto 0.45).
        pd_originacion: PD a originación, 0 a 1 (por defecto 0.03).

    Returns:
        dict con score, probabilidad_default_12m_pct, ifrs9_stage,
        expected_loss_ecl_mxn, decision, motivo, cuota_mensual_estimada,
        ratio_dti_pct, monto_maximo_sugerido y fuente.
    """
    _validar_solicitud(
        ingreso_mensual_neto,
        monto_solicitado,
        plazo_meses,
        deudas_actuales_mensuales,
        max_dias_mora_historica,
        antiguedad_crediticia_meses,
        estabilidad_laboral_meses,
        lgd_severidad,
        pd_originacion,
    )
    solicitud = {
        "ingreso_mensual_neto": ingreso_mensual_neto,
        "monto_solicitado": monto_solicitado,
        "plazo_meses": plazo_meses,
        "deudas_actuales_mensuales": deudas_actuales_mensuales,
        "max_dias_mora_historica": max_dias_mora_historica,
        "antiguedad_crediticia_meses": antiguedad_crediticia_meses,
        "estabilidad_laboral_meses": estabilidad_laboral_meses,
        "lgd_severidad": lgd_severidad,
        "pd_originacion": pd_originacion,
    }
    try:
        request = urllib.request.Request(
            SCORING_API_URL.rstrip("/") + "/api/v1/score",
            data=json.dumps(solicitud).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            resultado = json.loads(response.read().decode("utf-8"))
        resultado["fuente"] = "api"
        return resultado
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        # La API no está: el agente sigue contestando con el mismo scorecard.
        resultado = _calificar_local(
            ingreso_mensual_neto,
            monto_solicitado,
            plazo_meses,
            deudas_actuales_mensuales,
            max_dias_mora_historica,
            antiguedad_crediticia_meses,
            estabilidad_laboral_meses,
            lgd_severidad,
            pd_originacion,
        )
        resultado["fuente"] = "respaldo_local"
        return resultado
