"""Genera data/lendingclub_train.csv desde el parquet verificado de LendingClub.

La cartera real compartida por toda la columna de crédito: el split train
de LendingClub (Hugging Face ``zyplai/stabilization-uplift``,
``lending_club/train.parquet``), descargado el 4 dic 2026, 50,000 préstamos
x 112 columnas, SHA-256
``5780cb1819e822325946db81ad2280e6bbab92c1c0412e9ac4d5f234d4eb69ab``.

No se submuestrea: el archivo es el split train completo (50,000 filas),
así los seis repos de crédito comparten exactamente las mismas cifras.
El CSV que sale de aquí es lo único que lee el agente (``data.py``).

Reglas de construcción (todas verificables contra el parquet):

- Un préstamo es un renglón; su id es ``LC-000001`` ... ``LC-050000`` en
  el orden del parquet, que es el orden publicado del split.
- Segmento = ``grade`` de LendingClub (A-G): es la segmentación de
  riesgo que la propia originadora publica, y ordena el impago
  (A 6% -> G 44%).
- EAD = ``funded_amnt`` (lo financiado al originar). El principal vivo
  (``out_prncp``) ya no es exposición para la mayoría: 39,320 préstamos
  están liquidados y su ``out_prncp`` es cero.
- Estatus: ``vigente`` si está pagado (Fully Paid, incluso con la nota
  "Does not meet the credit policy"); ``vencido`` si está moroso ahora
  (Late 16-30, Late 31-120, In Grace Period); ``incumplido`` si se
  canceló por impago (Charged Off, Default, y los 21 "Does not meet
  the credit policy. Status:Charged Off", que también se cancelaron).
- PD del préstamo = tasa de incumplimiento observada de su grado
  (incumplidos / préstamos del grado). Es una PD a vida del préstamo
  (los préstamos se observaron hasta liquidarse o cancelarse), no a 12
  meses: la pérdida esperada que sale de aquí es, por tanto, una EL de
  vida. No hay PD a 12 meses observada en el archivo.
- LGD del préstamo = LGD observada de su grado entre los incumplidos,
  en la definición PRIMARIA de la columna (aviso de coordinación del
  4 dic 2026): pérdida realizada sobre el principal que entró en
  impago. En la notación del aviso, LGD = 1 - recoveries /
  outstanding-principal-at-default, donde recoveries = ``total_pymnt``
  (todo lo cobrado del préstamo: cuotas, intereses, comisiones y
  recoveries post-castigo) y outstanding-principal-at-default =
  ``funded_amnt`` agregado de los préstamos incumplidos del grado (el
  principal que entró en impago). Por préstamo, la pérdida es
  ``max(funded_amnt - total_pymnt, 0)``: un préstamo que pagó de más
  en comisiones no es una pérdida negativa, es un préstamo que pagó.
  La identidad contable se verifica en el archivo: ``total_pymnt =
  total_rec_prncp + total_rec_int + total_rec_late_fee + recoveries``
  al centavo. La LGD primaria global es 46.26% y la EL que sale de
  ella, $67,720,539.36, reproduce el método publicado de
  ``credit-risk-portfolio-analytics`` ($67,645,508.69 con 3 segmentos;
  aquí son 7 grados, de ahí los $75,031 de diferencia, 0.11%) y la
  pérdida realizada total, $69,132,969.80, coincide al centavo.
  La LGD apenas varía por grado (44-49%): una vez que el acreditado
  se cancela, el resultado de la recuperación es parecido sea cual
  sea el grado; el riesgo vive en la PD, no en la LGD.
- Variante SECUNDARIA (la del tablero): LGD = 1 - recoveries /
  funded_amnt, con recoveries = solo la columna ``recoveries``
  (post-castigo) y el mismo denominador. Global 92.1%, EL
  $134,845,541.51, el ~$135M del tablero. Se reporta como secundaria
  porque ignora los ~$70M que los incumplidos sí pagaron en cuotas
  antes del castigo: mide lo que se recupera DESPUÉS del castigo,
  no lo que se pierde sobre lo financiado. No va en el CSV.
  (Lectura literal descartada: tomar outstanding-principal-at-default
  como ``funded_amnt - total_rec_prncp`` daría LGD 88.86% y EL
  ~$130M, que no cuadra con ninguno de los dos números publicados;
  y la columna ``out_prncp`` de los cancelados es cero, así que no
  puede ser el denominador.)

Recalibración del scorecard (misma pasada): el script también resuelve
el desplazamiento de intercepto que iguala la PD media que el scorecard
actual predice sobre estos 50,000 préstamos con la tasa de
incumplimiento observada. Los insumos del scorecard se mapean así:
ingreso mensual = ``annual_inc`` / 12; DTI = ``dti`` / 100 (en el
archivo viene en por ciento, media 18.25); mora = 90 días si hubo 90+
DPD en 24 meses (``num_tl_90g_dpd_24m``) o alguna cuenta 120+ DPD
(``num_accts_ever_120_pd``), 30 días si hubo 30+ DPD en 2 años
(``delinq_2yrs`` o ``num_tl_30dpd``), 0 si no; antigüedad crediticia =
meses entre ``earliest_cr_line`` e ``issue_d``; estabilidad laboral =
``emp_length_int`` en años a meses; monto = ``funded_amnt``; plazo =
``term``. Se excluyen 13 préstamos sin ingreso o sin DTI.

Solo necesita pandas + pyarrow para leer el parquet (no forman parte
de ``requirements.txt``: el agente en producción no los usa).

Uso::

    python3 scripts/build_lendingclub_sample.py [--parquet RUTA] [--salida RUTA]
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

import numpy as np
import pandas as pd

PARQUET_DEFECTO = (
    Path.home()
    / "workspace"
    / "real-data"
    / "fannie-mae"
    / "lendingclub-zyplai-train.parquet"
)
SALIDA_DEFECTO = (
    Path(__file__).resolve().parent.parent / "data" / "lendingclub_train.csv"
)

# El split train trae el impago en dos sabores de texto: el estatus
# exacto ("Charged Off", "Default") y la misma cancelación con la nota
# de política ("Does not meet the credit policy. Status:Charged Off").
# Un castigo es un castigo lleve la nota que lleve: los 21 de la nota
# también incumplen. El informe de reconocimiento cuenta 9,680
# "Charged Off" exactos (19.36%); aquí son 9,703 incumplidos (19.41%).
ESTATUS_VIGENTE = {
    "Fully Paid",
    "Does not meet the credit policy. Status:Fully Paid",
}
ESTATUS_VENCIDO = {
    "Late (16-30 days)",
    "Late (31-120 days)",
    "In Grace Period",
}
ESTATUS_INCUMPLIDO = {
    "Charged Off",
    "Default",
    "Does not meet the credit policy. Status:Charged Off",
}

# Scorecard actual (credit_risk_agent/tools.py, _SCORECARD) antes de la
# recalibración: se reproduce aquí para resolver el desplazamiento sin
# importar el paquete del agente.
_SCORECARD_VIEJO = {
    "logit_intercept": -1.8,
    "dti_high": 0.50, "dti_high_weight": 1.35,
    "dti_mid": 0.40, "dti_mid_weight": 0.70,
    "dti_low": 0.25, "dti_low_weight": -0.55,
    "mora_severe_days": 90, "mora_severe_weight": 2.20,
    "mora_mild_days": 30, "mora_mild_weight": 1.10,
    "mora_clean_weight": -0.60,
    "history_long_months": 36, "history_long_weight": -0.50,
    "history_short_months": 12, "history_short_weight": 0.45,
    "stability_long_months": 24, "stability_long_weight": -0.40,
    "stability_short_months": 6, "stability_short_weight": 0.50,
}


def _estatus(loan_status: str) -> str:
    if loan_status in ESTATUS_VIGENTE:
        return "vigente"
    if loan_status in ESTATUS_VENCIDO:
        return "vencido"
    if loan_status in ESTATUS_INCUMPLIDO:
        return "incumplido"
    raise ValueError(f"loan_status sin mapeo: {loan_status!r}")


def _logit_scorecard(d: pd.DataFrame) -> np.ndarray:
    """El logit del scorecard actual para cada préstamo mapeado."""
    c = _SCORECARD_VIEJO
    logit = np.full(len(d), c["logit_intercept"], dtype=float)
    logit += np.where(
        d["dti_sc"] > c["dti_high"], c["dti_high_weight"],
        np.where(
            d["dti_sc"] > c["dti_mid"], c["dti_mid_weight"],
            np.where(d["dti_sc"] < c["dti_low"], c["dti_low_weight"], 0.0),
        ),
    )
    logit += np.where(
        d["mora_dias"] >= c["mora_severe_days"], c["mora_severe_weight"],
        np.where(
            d["mora_dias"] >= c["mora_mild_days"], c["mora_mild_weight"],
            np.where(d["mora_dias"] == 0, c["mora_clean_weight"], 0.0),
        ),
    )
    logit += np.where(
        d["antig_meses"] >= c["history_long_months"], c["history_long_weight"],
        np.where(
            d["antig_meses"] < c["history_short_months"],
            c["history_short_weight"], 0.0,
        ),
    )
    logit += np.where(
        d["estab_meses"] >= c["stability_long_months"],
        c["stability_long_weight"],
        np.where(
            d["estab_meses"] < c["stability_short_months"],
            c["stability_short_weight"], 0.0,
        ),
    )
    return logit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parquet", type=Path, default=PARQUET_DEFECTO)
    parser.add_argument("--salida", type=Path, default=SALIDA_DEFECTO)
    args = parser.parse_args()

    df = pd.read_parquet(args.parquet)
    assert len(df) == 50_000, f"se esperaban 50,000 filas, hay {len(df)}"
    df["estatus"] = df["loan_status"].map(_estatus)
    df["es_default"] = (df["estatus"] == "incumplido").astype(int)

    # PD y LGD observadas por grado. LGD primaria (columna): pérdida
    # realizada sobre el principal que entró en impago; ver el
    # docstring del módulo para el denominador y la variante secundaria.
    stats = {}
    for grado, sub in df.groupby("grade", sort=True):
        inc = sub[sub["es_default"] == 1]
        pd_grado = len(inc) / len(sub)
        perdida_realizada = (
            inc["funded_amnt"] - inc["total_pymnt"]
        ).clip(lower=0).sum()
        lgd_grado = perdida_realizada / inc["funded_amnt"].sum()
        lgd_secundaria = 1.0 - inc["recoveries"].sum() / inc["funded_amnt"].sum()
        stats[grado] = (pd_grado, lgd_grado, lgd_secundaria)

    filas = []
    for i, (idx, r) in enumerate(df.iterrows(), start=1):
        pd_grado, lgd_grado, _lgd_sec = stats[r["grade"]]
        filas.append(
            {
                "id_credito": f"LC-{i:06d}",
                "segmento": r["grade"],
                "ead": round(float(r["funded_amnt"]), 2),
                "pd": round(pd_grado, 6),
                "lgd": round(lgd_grado, 6),
                "estatus": r["estatus"],
            }
        )

    args.salida.parent.mkdir(parents=True, exist_ok=True)
    with open(args.salida, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["id_credito", "segmento", "ead", "pd", "lgd", "estatus"]
        )
        writer.writeheader()
        writer.writerows(filas)

    # --- cifras de la cartera nueva (las que van al README) --------------
    ead_total = sum(f["ead"] for f in filas)
    el_total = sum(f["ead"] * f["pd"] * f["lgd"] for f in filas)
    vencido_ead = sum(f["ead"] for f in filas if f["estatus"] == "vencido")
    inc_ead = sum(f["ead"] for f in filas if f["estatus"] == "incumplido")
    pd_pond = sum(f["ead"] * f["pd"] for f in filas) / ead_total
    inc = df[df["es_default"] == 1]
    perdida_realizada = (inc["funded_amnt"] - inc["total_pymnt"]).clip(lower=0).sum()
    # EL con la LGD secundaria (variante del tablero), por grado.
    el_secundaria = sum(
        sub["funded_amnt"].sum()
        * (len(sub[sub["es_default"] == 1]) / len(sub))
        * stats[grado][2]
        for grado, sub in df.groupby("grade", sort=True)
    )
    print(f"filas: {len(filas)}")
    print(f"EAD total: ${ead_total:,.2f}")
    print(f"EL total (LGD primaria): ${el_total:,.2f} ({100 * el_total / ead_total:.2f}% del EAD)")
    print(f"EL total (LGD secundaria, tablero): ${el_secundaria:,.2f}")
    print(f"pérdida realizada en incumplidos: ${perdida_realizada:,.2f}")
    print(f"PD ponderada por EAD: {pd_pond:.4f}")
    print(f"incumplidos: {int(df['es_default'].sum())} "
          f"({100 * df['es_default'].mean():.2f}%), EAD ${inc_ead:,.2f}")
    print(f"morosidad (vencido/EAD): {100 * vencido_ead / ead_total:.2f}% "
          f"({int((df['estatus'] == 'vencido').sum())} créditos, "
          f"EAD ${vencido_ead:,.2f})")
    print("\npor grado (PD y LGD observadas):")
    for grado in sorted(stats):
        sub = df[df["grade"] == grado]
        pd_grado, lgd_grado, lgd_sec = stats[grado]
        print(
            f"  {grado}: n={len(sub):6d}  default={100 * sub['es_default'].mean():5.2f}%"
            f"  EAD=${sub['funded_amnt'].sum():,.0f}  PD={pd_grado:.4f}"
            f"  LGD={lgd_grado:.4f}  LGD_sec={lgd_sec:.4f}"
        )

    # --- recalibración del intercepto --------------------------------------
    # Mapeo de cada préstamo a los insumos del scorecard.
    issue = pd.to_datetime(df["issue_d"], format="%b-%Y", errors="coerce")
    ecl = pd.to_datetime(df["earliest_cr_line"], format="%b-%Y", errors="coerce")
    antig_meses = ((issue - ecl).dt.days / 30.44).round()
    term_meses = df["term"].str.extract(r"(\d+)")[0].astype(int)
    severa = (df["num_tl_90g_dpd_24m"].fillna(0) >= 1) | (
        df["num_accts_ever_120_pd"].fillna(0) >= 1
    )
    leve = (df["delinq_2yrs"].fillna(0) >= 1) | (
        df["num_tl_30dpd"].fillna(0) >= 1
    )
    mora_dias = np.where(severa, 90, np.where(leve, 30, 0))
    ingreso_mensual = df["annual_inc"] / 12.0
    # La DTI de LendingClub viene en por ciento (media 18.25).
    dti_frac = df["dti"] / 100.0
    tasa_mensual = 0.35 / 12.0
    cuota = (df["funded_amnt"] * tasa_mensual) / (
        1.0 - (1.0 + tasa_mensual) ** -term_meses
    )
    dti_sc = (dti_frac * ingreso_mensual + cuota) / ingreso_mensual
    valido = (df["annual_inc"] > 0) & df["dti"].notna() & antig_meses.notna()
    d = pd.DataFrame(
        {
            "es_default": df["es_default"],
            "mora_dias": mora_dias,
            "antig_meses": antig_meses.astype("Int64"),
            "estab_meses": (df["emp_length_int"] * 12).round().astype(int),
            "dti_sc": dti_sc,
        }
    )[valido].copy()
    d["antig_meses"] = d["antig_meses"].astype(int)
    logit = _logit_scorecard(d)
    obs = d["es_default"].mean()
    pred_antes = (1.0 / (1.0 + np.exp(-logit))).mean()
    # Bisección: el delta que iguala la PD media predicha con la observada.
    lo, hi = -5.0, 5.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if (1.0 / (1.0 + np.exp(-(logit + mid)))).mean() < obs:
            lo = mid
        else:
            hi = mid
    delta = (lo + hi) / 2
    print(f"\ncalibración del scorecard (n={len(d)} préstamos válidos):")
    print(f"  PD media predicha (intercepto -1.8): {100 * pred_antes:.2f}%")
    print(f"  incumplimiento observado: {100 * obs:.2f}% (brecha {100 * (obs - pred_antes):+.2f} pp)")
    print(f"  delta = {delta:+.4f} -> intercepto nuevo = {-1.8 + delta:.4f}")
    print(f"  excluidos de la calibración: {int((~valido).sum())} (ingreso<=0 o DTI nula)")
    print(f"\nCSV escrito en {args.salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
