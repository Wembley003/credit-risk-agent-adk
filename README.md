# Agente de riesgo de crédito con Google ADK y Gemini

> **Resultado verificado:** responde en español sobre la cartera real de LendingClub (50,000 préstamos, 2007–2018): EAD **$721,548,750**, pérdida esperada **$67,720,539.36**, PD ponderada 20.29%, morosidad 2.31%, incumplimiento observado 19.41%. Las cifras las calculan herramientas de Python, nunca el modelo. 31 pruebas en verde.

Un agente de IA que responde preguntas sobre una cartera de crédito real en español:
exposición (EAD), pérdida esperada (EL), probabilidad de incumplimiento (PD)
y morosidad, por segmento. Está construido con el **Agent Development Kit
(ADK)** de Google y **Gemini**, y las cifras las calcula con herramientas de
Python, no con el modelo: el agente nunca inventa números.

## Qué demuestra

- **ADK**: definición del agente (`Agent`), instrucciones y herramientas.
- **Function tools**: 5 herramientas en Python puro (`resumen_cartera`,
  `desglose_por_segmento`, `mayores_exposiciones`, `creditos_vencidos`,
  `calificar_solicitud_credito`).
- **Agente + API**: `calificar_solicitud_credito` califica solicitudes
  nuevas con la API de Java (`credit-risk-scoring-api-java`, ver abajo) y
  usa el mismo scorecard embebido si la API no está levantada.
- **Gemini**: el modelo decide qué herramienta usar y redacta la respuesta.
- **Pruebas sin llave**: las herramientas se prueban con `pytest`, sin API.

## Requisitos

- Python 3.10 o superior.
- Una llave gratuita de Google AI Studio (solo para hablar con el agente;
  la demo y las pruebas no la necesitan).

## Instalación

```bash
git clone https://github.com/Wembley003/credit-risk-agent-adk.git
cd credit-risk-agent-adk
python -m venv .venv
source .venv/bin/activate   # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Llave gratuita de Gemini

1. Entra a [Google AI Studio](https://aistudio.google.com/) con tu cuenta de Google.
2. Crea una llave en **Get API key** (nivel gratuito).
3. Guárdala en un archivo `.env` (hay un ejemplo en `.env.example`):

```bash
cp .env.example .env
# edita .env y pega tu llave en GOOGLE_API_KEY
```

ADK la lee automáticamente. Nunca subas el `.env` a Git (ya está en
`.gitignore`).

## Cómo correr el agente

Interfaz web (recomendada):

```bash
adk web
```

Abre http://localhost:8000, elige `credit_risk_agent` y pregunta, por ejemplo:

- ¿Cuál es la exposición total y la pérdida esperada de la cartera?
- ¿Qué grado concentra la mayor pérdida esperada?
- ¿Cuáles son los 5 créditos con mayor exposición?
- ¿Cuál es la tasa de default observada y la morosidad?

En terminal:

```bash
adk run credit_risk_agent
```

## Demo sin llave

Las herramientas funcionan sin Gemini. Para ver las cifras que el agente
usaría:

```bash
python demo.py
```

## Pruebas

```bash
pip install pytest
pytest
```

Las pruebas recalculan cada métrica directamente desde el CSV, por un camino
independiente al del código del agente. **31 pruebas, todas en verde**,
incluidas las de capas (`tests/test_layers.py`): verifican que el
agente solo usa las cinco herramientas, que las reglas dan las cifras
conocidas y que las capas no se mezclan (las reglas corren con openpyxl
y sqlite3 bloqueados). Las pruebas no llaman a Gemini.

```bash
./run_tests.sh   # lo mismo, buscando el venv solo
```

## Calificar solicitudes: la API de Java

Además de analizar la cartera, el agente califica solicitudes de crédito
nuevas con la herramienta `calificar_solicitud_credito`: score 300-850,
PD a 12 meses, pérdida esperada, etapa NIIF 9 y decisión
(APROBADO_AUTOMATICO, APROBADO_CONDICIONADO, REVISION_MANUAL o
RECHAZADO). La herramienta pregunta primero a la API de Java
[`credit-risk-scoring-api-java`](https://github.com/Wembley003/credit-risk-scoring-api-java)
— el mismo scorecard que el motor de Python, servido por Spring Boot — y
si la API no está levantada calcula lo mismo con el scorecard embebido,
avisando en `fuente` (`api` o `respaldo_local`).

```bash
# Levantar la API (en el repo credit-risk-scoring-api-java):
./mvnw spring-boot:run   # escucha en http://localhost:8080
```

La URL de la API se configura con la variable de entorno
`SCORING_API_URL` (por defecto `http://localhost:8080`). Sin la API, el
agente sigue contestando: el respaldo local da los mismos números
(verificado en `tests/test_tools.py` con los casos del motor).

### Recalibración del scorecard (4 dic 2026)

El scorecard se recalibró sobre la cartera real: el intercepto pasó de
-1.8 a **-1.2069** (desplazamiento +0.5931, resuelto en
`scripts/build_lendingclub_sample.py`). El scorecard viejo, aplicado a
los 50,000 préstamos reales, predecía una PD media de 13.17% cuando el
incumplimiento observado es 19.41%: la corrección es de nivel, no de
forma — los pesos por banda y los umbrales de decisión (520/580/680)
no se tocaron, porque un score de 680 sigue significando lo mismo
(PD 2.44%). Cada score baja 34.25 puntos. La API de Java todavía tiene
el intercepto viejo (commit `ac8f8aa`, 4 dic 2026): la tabla de abajo
es la referencia con la que debe conciliarse cuando adopte la
recalibración. El motor de Python (`credit-risk-scoring-engine`) tiene
los valores viejos (658/349/689) hasta que se recalibre igual.

| Caso | Solicitud | Score | PD 12m | Stage | EL (MXN) | Decisión |
|---|---|---|---|---|---|---|
| A — referencia | $58,000 ingr., $180,000, 24 m, sin mora | **623** (antes 658) | 6.26% | STAGE_2_LIFETIME_SICR | $9,818.83 | APROBADO_CONDICIONADO |
| B — 120 días mora | $30,000 ingr., $100,000, 12 m, 120 días mora | **315** (349) | 93.36% | STAGE_3_DEFAULT | $45,000.00 | RECHAZADO |
| C — perfil fuerte | $90,000 ingr., $120,000, 12 m, sin mora | **655** (689) | 3.71% | STAGE_1_PERFORMING_12M | $2,002.31 | APROBADO_CONDICIONADO |
| D — SICR (45 días) | $40,000 ingr., $200,000, 36 m, 45 días mora | **433** (467) | 64.41% | STAGE_2_LIFETIME_SICR | $95,491.09 | RECHAZADO |
| E — revisión manual | $50,000 ingr., $150,000, 18 m, sin mora | **531** (565) | 24.84% | STAGE_2_LIFETIME_SICR | $23,521.42 | REVISION_MANUAL |
| F — veto por DTI | $20,000 ingr., $150,000, 24 m, DTI 83.89% | **545** (580) | 20.47% | STAGE_2_LIFETIME_SICR | $24,810.90 | RECHAZADO |

Dos consecuencias honestas de la recalibración. Primera: el caso A
ahora cae en STAGE_2 (su PD 6.26% es 2.09 veces la PD de originación
del 3%). Segunda: el mejor score alcanzable es **655** y el umbral de
aprobación automática sigue en 680, así que **ningún perfil se aprueba
en automático** por ahora: el mejor perfil cae en
APROBADO_CONDICIONADO. Eso es lo que corresponde a una cartera donde 1
de cada 5 préstamos se cancela por impago; bajar el umbral para
recuperar el automático sería aprobar préstamos más riesgosos con el
mismo sello. El rango alcanzable es 300–655 (antes 311–689) y el peor
perfil choca con el riel de 300.

Hallazgo que se documenta y no se esconde: las bandas de mora pesan
demasiado para esta cartera. Con la recalibración, la PD predicha por
banda de mora es 7.2% (limpia) / 27.4% (30 días) / 50.2% (90 días)
contra 18.6% / 20.2% / 21.0% observados. El mapeo de mora es débil
(`delinq_2yrs` solo cubre 2 años; un moroso de hace 3 años parece
limpio) y LendingClub ya filtra en originación, así que el pasado
moroso apenas separa el impago futuro en esta población. Cambiar los
pesos de mora sería estimar otro modelo; queda como trabajo futuro, no
como un ajuste silencioso. El `lgd_severidad` por defecto del
scorecard (0.45) tampoco se tocó: es el contrato compartido con el
API Java; la LGD observada de la cartera es 46.26% (ver Datos).

## Guardar snapshots: SQLite + Excel (nuevo)

El agente calcula las métricas cada vez que se le pregunta, pero no
guarda nada: si mañana cambia el CSV, el número de hoy se pierde.
Ahora cada snapshot queda guardado en SQLite (`persistence.py`) con
el resumen, el desglose por segmento, las mayores exposiciones y los
créditos vencidos, y se exporta a Excel (`excel_export.py`) con
cuatro hojas. Las cifras salen de las mismas herramientas que usa el
agente para responder, así que lo guardado es exactamente lo que el
agente diría si le preguntaran.

## Tablas dinámicas y Access

El Excel lleva además dos **tablas dinámicas nativas**: «Dinámica por
segmento» (EAD, pérdida esperada y créditos por segmento) y «Dinámica
por estatus» (EAD, pérdida esperada y número de créditos vigente /
vencido dentro del top de exposiciones). Son nativas —definición,
caché y registros dentro del `.xlsx`—, así que Excel las filtra y
recalcula al abrir; si una hoja de origen no tiene filas, su pivote se
salta sin romper la exportación. El helper que las construye está en
`credit_risk_agent/pivot_table.py`.

Y hay una base **real** de Access en `access/credit-risk-agent-adk.accdb`
(formato ACE14): las 4 tablas del snapshot con sus tipos y filas, lista
para abrir en Access. Se regenera con `./access/build_access.sh
snapshots.db credit-risk-agent-adk.accdb` (vuelca a CSV + schema con
`dump_access.py`, construye con Jackcess en Java y verifica con
mdbtools); los detalles y la nota sobre subir el `.accdb` binario por
web están en `access/README.md`. El DDL de referencia sigue en
`sql/schema_access.sql`.

```python
from credit_risk_agent import persistence, excel_export

snap_id = persistence.store_snapshot("snapshots.db")
excel_export.export_workbook("snapshots.db", "cartera.xlsx")
```

## Estructura

```text
credit-risk-agent-adk/
├── credit_risk_agent/
│   ├── __init__.py      # expone root_agent (lo que busca ADK)
│   ├── agent.py         # definición del agente: modelo, instrucción, herramientas
│   ├── tools.py         # cálculo de métricas (EAD, EL, PD, morosidad)
│   ├── data.py          # lectura del CSV (la única puerta a los datos)
│   ├── persistence.py   # SQLite: snapshots de la cartera
│   ├── excel_export.py  # exporta un snapshot a Excel (4 hojas + 2 pivotes)
│   └── pivot_table.py   # tablas dinámicas nativas de Excel (openpyxl)
├── access/              # .accdb real + CSV/schema + constructor (Jackcess)
│   ├── credit-risk-agent-adk.accdb
│   ├── dump_access.py   # vuelca SQLite a CSV + schema
│   ├── AccessBuilder.java / build_access.sh  # construyen el .accdb
│   └── README.md        # cómo regenerarlo y cómo subirlo a GitHub
├── sql/
│   └── schema_access.sql  # DDL para Access (solo esquema, sin probar en Access)
├── data/
│   └── lendingclub_train.csv   # cartera real LendingClub (50,000 préstamos)
├── scripts/
│   └── build_lendingclub_sample.py  # genera el CSV desde el parquet verificado
├── tests/
│   ├── test_tools.py    # pruebas de las herramientas (sin llave de API)
│   ├── test_persistence.py
│   ├── test_excel_export.py
│   ├── test_access.py
│   └── test_layers.py   # las tres capas no se mezclan + cifras conocidas
├── run_tests.sh         # corre pytest buscando el venv
├── demo.py              # muestra las cifras sin llamar a Gemini
├── requirements.txt
├── .env.example
└── LICENSE
```

## Capas

Tres capas; Bronce/Plata/Oro **no** aplica aquí (el agente lee un solo
CSV pequeño al vuelo y calcula las métricas en el momento; no hay
staging crudo → limpio → agregado que ordenar, así que forzarlo sería
ponerle nombres a algo que no existe):

- **Capa del cliente (presentación)** — `agent.py` (la interfaz con la
  que habla el usuario) y `demo.py`. Nunca tocan los datos ni el
  almacenamiento directo: solo llaman a las herramientas.
- **Capa de reglas de negocio** — `tools.py`: las fórmulas (EL = EAD x
  PD x LGD, PD ponderada, morosidad, desglose por segmento). Son
  funciones puras de Python, probables sin llave de API.
- **Capa de consultas o análisis** — `data.py` (la lectura del CSV),
  `persistence.py` (snapshots en SQLite), `excel_export.py` y
  `pivot_table.py` (más `sql/schema_access.sql` y `access/`).

Nota de frontera: en este proyecto las herramientas SON la superficie
de consulta — el agente le pregunta a la cartera a través de ellas,
no con SQL. Por eso `tools.py` vive en Reglas (es dueño de las
fórmulas) y el lado de lectura/guardado vive en Consultas. La única
dependencia permitida entre esas dos capas es que las reglas lean los
datos (`data.py`); nunca tocan el almacenamiento.

## Datos

La cartera de `data/lendingclub_train.csv` es **real**: 50,000 préstamos
personales de LendingClub, generada por
`scripts/build_lendingclub_sample.py` desde el archivo verificado. La
cartera sintética de 24 créditos ya no existe en el repo.

### Procedencia

| Item | Detalle |
|---|---|
| Fuente | Hugging Face, dataset `zyplai/stabilization-uplift`, archivo `lending_club/train.parquet` (subconjunto documentado del archivo original de LendingClub) |
| URL | https://huggingface.co/datasets/zyplai/stabilization-uplift/resolve/main/lending_club/train.parquet |
| Descarga | 4 dic 2026, 7,116,352 bytes |
| SHA-256 | `5780cb1819e822325946db81ad2280e6bbab92c1c0412e9ac4d5f234d4eb69ab` |
| Cobertura | 50,000 préstamos × 112 columnas; `issue_d` 2007-07 → 2018-03 |
| En este repo | `data/lendingclub_train.csv` (50,000 filas, 2.4 MB); el parquet no se sube |

No se submuestrea: el archivo es el split train completo, así los seis
repos de crédito de la columna comparten exactamente las mismas cifras.
El archivo canónico completo (1.67 GB, ~1.35M préstamos) no se descargó.

### Definiciones (todas observadas, nada supuesto)

- **EAD** = `funded_amnt` (lo financiado al originar). El principal vivo
  (`out_prncp`) ya no es exposición para la mayoría: 39,320 préstamos
  están liquidados y su `out_prncp` es cero.
- **Segmento** = `grade` de LendingClub (A–G), la segmentación de riesgo
  que la propia originadora publica.
- **Estatus**: `vigente` si está pagado (Fully Paid, incluso con la nota
  "Does not meet the credit policy"); `vencido` si está moroso ahora
  (Late 16-30, Late 31-120, In Grace Period: 977 préstamos);
  `incumplido` si se canceló por impago (Charged Off, Default y los 21
  "Does not meet the credit policy. Status:Charged Off", que también se
  cancelaron: 9,703 préstamos, 19.41%).
- **Default**: el informe de reconocimiento cuenta 9,680 "Charged Off"
  exactos (19.36%); aquí se suman los 21 con nota de política, porque
  un castigo es un castigo lleve la nota que lleve. Es la misma
  definición que usa `credit-risk-portfolio-analytics`.
- **PD** de cada préstamo = tasa de incumplimiento observada de su grado.
  Es una PD **a vida del préstamo** (se observó cada préstamo hasta
  liquidarse o cancelarse), no a 12 meses: la EL que sale de aquí es
  una EL de vida.
- **LGD primaria** = pérdida realizada sobre el principal que entró en
  impago. En la notación del aviso de coordinación de la columna,
  LGD = 1 − recoveries / outstanding-principal-at-default, donde
  recoveries = `total_pymnt` (todo lo cobrado: cuotas, intereses,
  comisiones y recoveries post-castigo) y
  outstanding-principal-at-default = `funded_amnt` agregado de los
  préstamos incumplidos del grado (el principal que entró en impago).
  Por préstamo la pérdida es `max(funded_amnt − total_pymnt, 0)`. La
  identidad contable se verifica en el archivo: `total_pymnt =
  total_rec_prncp + total_rec_int + total_rec_late_fee + recoveries`
  al centavo. **Denominador explícito: el `funded_amnt` de los
  incumplidos del grado, no el de toda la cartera y no `out_prncp`**
  (la columna `out_prncp` de los cancelados es cero, así que no puede
  ser el denominador).
- **LGD secundaria** (la del tablero, reportada aparte, no va en el
  CSV): LGD = 1 − recoveries / funded_amnt, con recoveries = solo la
  columna `recoveries` (post-castigo). Mide lo que se recupera DESPUÉS
  del castigo, no lo que se pierde sobre lo financiado: ignora los
  ~$70M que los incumplidos sí pagaron en cuotas antes del castigo.

### Cifras (las que reporta el agente)

| Grado | Créditos | EAD (USD) | PD obs. | LGD primaria | EL (USD) | Morosidad |
|---|---|---|---|---|---|---|
| A | 8,679 | $120,450,550 | 6.01% | 43.95% | $3,183,609.28 | 0.64% |
| B | 14,483 | $190,635,800 | 12.82% | 45.55% | $11,134,017.56 | 1.57% |
| C | 14,209 | $202,301,675 | 21.91% | 46.71% | $20,701,359.51 | 3.08% |
| D | 7,489 | $113,781,100 | 29.48% | 46.53% | $15,610,104.10 | 2.80% |
| E | 3,626 | $65,421,175 | 37.23% | 45.42% | $11,061,863.82 | 3.45% |
| F | 1,166 | $21,931,000 | 42.88% | 48.74% | $4,583,837.34 | 3.90% |
| G | 348 | $7,027,450 | 43.97% | 46.79% | $1,445,747.76 | 5.08% |
| **Total** | **50,000** | **$721,548,750** | **19.41%** | **46.26%** | **$67,720,539.36** | **2.31%** |

- **EAD total: $721,548,750.00 · EL (LGD primaria): $67,720,539.36
  (9.39% del EAD) · PD ponderada por EAD: 20.29% · Morosidad:
  $16,637,050.00 (2.31%) · Incumplidos: 9,703, EAD $149,439,825.00.**
- **EL con la LGD secundaria: $134,845,541.51** (LGD 92.1%), el ~$135M
  del tablero.
- **Pérdida realizada en incumplidos: $69,132,969.80.** La EL primaria
  queda 2.0% por debajo de lo que realmente se perdió: el modelo es
  conservador en el agregado porque la PD y la LGD por grado se
  multiplican sobre promedios, no préstamo a préstamo.
- **Conciliación con la columna**: `credit-risk-portfolio-analytics`
  publica EL $67,645,508.69 con la misma fórmula y 3 segmentos
  (PRIME/NEAR_PRIME/SUBPRIME); aquí son 7 grados, de ahí los $75,031
  de diferencia (0.11%). La pérdida realizada coincide al centavo.
  La LGD apenas varía por grado (44–49%): una vez que el acreditado
  se cancela, el resultado de la recuperación es parecido sea cual sea
  el grado; el riesgo vive en la PD, no en la LGD.
- **Antes (cartera sintética de 24 créditos)**: EAD $17,955,000, EL
  $358,595, PD ponderada 4.30%, morosidad 31.30%. La cartera real es
  40 veces mayor en exposición y su EL es 189 veces mayor: los
  préstamos personales sin garantía de 2007–2018 incumplen mucho más
  (19.41%) y recuperan mucho menos (LGD 46%) que la demostración.

### Limitaciones honestas

- Son préstamos personales **sin garantía**: no hay LTV ni UPB
  hipotecario (no existe colateral).
- Es el split train de 50,000 préstamos, no el archivo completo de
  ~1.35M: las cifras son estimaciones de esa población.
- La PD es a vida del préstamo, no a 12 meses; no hay PD a 12 meses
  observada en el archivo.
- FICO viene por rango (`fico_range_low`/`fico_range_high`), no es un
  score exacto; el segmento usa el grado, no el FICO.
- 13 préstamos sin ingreso o sin DTI se excluyen solo de la
  calibración del scorecard; siguen en la cartera y en todas las
  cifras de arriba.

## Notas

- El modelo es `gemini-3.6-flash` (actualizado el 22 nov 2026: Google retiró `gemini-2.0-flash`; `gemini-2.5-flash` ya no está disponible para usuarios nuevos; `gemini-3.7-flash` y `gemini-3.8-flash` estaban saturados con 503; `gemini-3.6-flash` verificado funcionando). Si Google cambia el nombre del modelo,
  actualízalo en `credit_risk_agent/agent.py`.
- La pérdida esperada se calcula como EL = EAD × PD × LGD; la PD ponderada y
  la morosidad se ponderan por exposición (EAD). La PD y la LGD de la
  cartera son observadas por grado (ver Datos); la EL es por tanto una
  EL de vida, no a 12 meses.
- El `lgd_severidad` por defecto al calificar solicitudes (0.45) es el
  contrato compartido con el API Java; la LGD observada de la cartera
  es 46.26%.

## Licencia

MIT. Ver `LICENSE`.


---

## Contacto

¿Tienes una cartera de crédito y necesitas medir su riesgo? Ofrezco diagnóstico de riesgo de crédito y tableros Power BI para cajas populares, SOFOMs y fintechs: wembleibarra@gmail.com · [LinkedIn](https://www.linkedin.com/in/wembley-ibarra) · [github.com/Wembley003](https://github.com/Wembley003)
