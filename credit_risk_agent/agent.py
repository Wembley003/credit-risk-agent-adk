"""
Capa: Cliente (presentación) — el que pregunta y responde, usando solo las herramientas.
Agente de análisis de cartera de crédito con Google ADK y Gemini.

El agente responde preguntas en español sobre la cartera real de
LendingClub (`data/lendingclub_train.csv`, 50,000 préstamos) usando
herramientas de Python para calcular las cifras. Nunca inventa cifras:
todo número viene de las herramientas.
"""

from google.adk.agents import Agent

from .tools import (
    calificar_solicitud_credito,
    creditos_vencidos,
    desglose_por_segmento,
    mayores_exposiciones,
    resumen_cartera,
)

INSTRUCCION = """Eres un analista de riesgo de crédito. Respondes en español, de forma breve y con cifras.

Reglas:
- Para cualquier cifra de la cartera (exposición, pérdida esperada, PD, morosidad) usa SIEMPRE las herramientas; nunca inventes ni estimes cifras.
- Para calificar una solicitud de crédito nueva usa SIEMPRE `calificar_solicitud_credito`; nunca inventes ni estimes el score. Si la herramienta dice `fuente: respaldo_local`, aclara que la API de scoring no estaba disponible y el cálculo se hizo con el scorecard embebido.
- Si una pregunta no se puede responder con las herramientas, dilo y explica qué dato faltaría.
- Explica cada cifra en una frase: qué mide y por qué importa.
- No das recomendaciones de inversión ni asesoría financiera personalizada.
"""

root_agent = Agent(
    name="credit_risk_agent",
    model="gemini-3.6-flash",
    description="Agente que analiza una cartera de crédito: exposición, pérdida esperada, PD y morosidad por segmento; y califica solicitudes nuevas con la API de scoring en Java.",
    instruction=INSTRUCCION,
    tools=[resumen_cartera, desglose_por_segmento, mayores_exposiciones, creditos_vencidos, calificar_solicitud_credito],
)
