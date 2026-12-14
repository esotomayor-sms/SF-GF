# sfgf-gatekeeper — Gate 2 clean-room del piloto SF-GF

Validador independiente que audita una Feature construida por Kiro contra su contrato (`requirements.md`, `design.md`, `.kiro/steering/`) usando agentes de **Google Antigravity**, y decide el veredicto con una **regla determinista**.

Vive en un **repositorio separado** del producto: el CI del producto lo instala fijando una versión, y el agente constructor no puede modificarlo.

## Qué corrige respecto de la plantilla original de SF-GF

| Discrepancia (ver `Analyze/03-discrepancias.md`) | Corrección |
| :--- | :--- |
| A1 `--hypothesis-max-examples` no existe | El pre-flight usa `--hypothesis-profile=gate` |
| A2 Fail-open (herramienta ausente, timeout, trazabilidad vacía) | Todo error de ejecución es `CRITICAL`; los requisitos esperados salen de `requirements.md` |
| A3 Capacidades por defecto del SDK | Herramientas y políticas **explícitas**: solo lectura, shell con lista blanca, workspace limitado al clean-room |
| A4 Juez y parte / contaminación de contexto | Corre en CI; los auditores reciben una copia por **lista blanca** (sin progreso, resúmenes ni revisiones del constructor) |
| B1 Pre-flight incompleto, sin abortar | Ruff, formato, mypy, arquitectura, tests con cobertura, bandit, pip-audit; si falla, no se invoca a los auditores |
| B2 / B19 Sin validación de schema | Salidas de auditores validadas con Pydantic (reintento si son inválidas) y reporte validado contra JSON Schema 1.2 |
| B3 PARTIAL/MISSING sin hallazgo | Genera hallazgo `CRITICAL` (`GK-TRACE-*`); propiedad PBT débil o faltante genera `HIGH` (`GK-PROP-*`) |
| B4 `--mode spec-only` inexistente | Implementado (auditoría del spec antes del Gate 1) |
| B5 `evaluated_commit: "HEAD"` | SHA real (`git rev-parse HEAD`) o `--commit` |
| B6 Nadie registra intentos | `--update-meta` incrementa `attempts` solo para `GATE_2_RESULT`; un incidente de infraestructura no altera la Feature |
| B16 `reporte_qa.md` | El auditor funcional lo devuelve en el JSON (`qa_report_markdown`) y el orquestador escribe `qa-report.md` |
| B20 Seguridad sin revisión de dependencias | Incluida en el prompt 03 |

## Uso

```bash
uv sync --extra antigravity          # en CI; localmente alcanza con `uv sync`
uv run sfgf-gatekeeper run \
  --workspace <ruta-del-producto> \
  --spec .kiro/specs/FEAT-XXX-<slug> \
  --output-dir gate-out \
  --update-meta
```

| Opción | Uso |
| :--- | :--- |
| `--mode full` / `spec-only` | Gate 2 completo o auditoría del spec (Gate 1) |
| `--backend antigravity` / `fixtures` | Agentes reales o respuestas grabadas (`--fixtures-dir`), para ensayar sin credenciales |
| `--profile python-uv` | Perfil de comandos del pre-flight (definido acá, no en el producto) |
| `--skip-preflight` | Solo ensayos: registra un `CRITICAL` y nunca aprueba |
| `--preview-url` | URL para el QA en navegador del auditor funcional |
| `--max-auditor-input-chars N` | Tope opcional por auditor para los caracteres de prompt y tarea |
| `--max-auditor-model-calls N` | Tope opcional por auditor para llamadas al modelo, incluidos reintentos |

Códigos de salida: `0` APPROVED · `1` REJECTED o incidente · `2` error de uso o configuración.

**Incidentes de infraestructura.** Un auditor obligatorio que falla, devuelve JSON inválido o queda incompleto produce `classification: INFRASTRUCTURE_INCIDENT`, conserva la trazabilidad `MISSING` y no registra ni incrementa un intento de Gate 2, incluso con `--update-meta`. Solo `classification: GATE_2_RESULT` puede actualizar `feature-meta.yaml`. El reporte distingue ambas situaciones para que un 429/no-JSON no se atribuya a la Feature.

**Falla cerrado.** Una falla del propio Gate (clean-room que no se arma, `feature-meta.yaml` ilegible
o que no se puede actualizar, un chequeo que lanza, un auditor que revienta, un error interno) termina
en un reporte `REJECTED` con un hallazgo `CRITICAL` (`GK-CLEANROOM`, `GK-META`, `GK-AUDITOR`,
`GK-INTERNAL` o `PREFLIGHT-*`) y código `1`; nunca en un traceback ni en un reporte `APPROVED`. Si ni
siquiera se puede escribir el reporte, sale con `1` y un mensaje en stderr. Una falla interna
(`GK-INTERNAL`) no cuenta como intento del constructor. Un `feature-meta.yaml` sin `lifecycle` o sin el
bloque del Gate 2 se completa; si no se puede actualizar con seguridad, no se toca y el reporte lo dice.
`feature_id` puede ser `UNKNOWN` cuando no hay forma de identificar la Feature.

**Referencias verificadas.** Después de los auditores, el Gatekeeper comprueba contra el clean-room cada
`implementation_refs` (el archivo existe y el rango de líneas es válido) y cada `test_refs` (el test está
definido en ese archivo, por AST). Una referencia inexistente, o una cláusula `VERIFIED` sin ninguna
referencia, genera un hallazgo `GK-REFS` HIGH: el veredicto no puede ser `APPROVED`. Es una comprobación
de existencia, no de que la referencia pruebe lo que el auditor dice (eso sigue siendo juicio suyo).

**Comandos permitidos a los auditores:** solo `uv run pytest`, `uv run python -m pytest` y `agent-browser`.
`git` se quitó: el clean-room no tiene `.git` y `git diff --no-index <ruta> <ruta>` lee cualquier archivo
del runner. Siguen sin restringirse `-c`, `-p` y `--rootdir` de pytest (cargan configuración o código
arbitrario): pendiente de la corrida real con el SDK.

**Integridad del clean-room.** Se toma una huella (sha256 por archivo) del clean-room antes de lanzar
los auditores y otra después. Si difiere, el veredicto es `REJECTED` con un hallazgo `GK-INTEGRITY`
`CRITICAL`, con cualquier backend: la garantía de solo lectura ya no depende solo de las políticas
del SDK (los auditores de OpenCode usaron un agente que puede escribir). No cuentan las cachés, la
cobertura ni `uv.lock`, que los auditores generan legítimamente al ejecutar `uv run pytest` dentro del
clean-room; sí cuentan el código, los tests, el steering y el contrato.

### Credenciales de Antigravity
Según el SDK: `GEMINI_API_KEY`, o Vertex con `GOOGLE_GENAI_USE_VERTEXAI=True`, `GOOGLE_CLOUD_PROJECT` y `GOOGLE_CLOUD_LOCATION` (ADC). En CI se recomienda Workload Identity en lugar de claves.

### Cuota y diagnóstico del proveedor
Los 429/503 se reintentan dentro del límite configurado, respetando `RetryInfo` o `retry after` y un jitter positivo. Los logs y reportes conservan solo una categoría saneada; nunca el cuerpo de respuesta del proveedor. Un 429 no revela presupuesto ni cuota restante. La cuota y facturación se consultan únicamente en la consola autorizada de uso/facturación de Google, sin registrar ni probar credenciales. Los límites opcionales `--max-auditor-input-chars` y `--max-auditor-model-calls` se aplican individualmente a cada auditor; omitirlos preserva el patrón de llamadas actual.

## Regla de decisión

`APPROVED` si y solo si:
1. el pre-flight pasó (y no fue omitido),
2. ningún auditor falló ni devolvió una salida inválida,
3. **todas** las cláusulas extraídas de `requirements.md` están `VERIFIED`,
4. no hay hallazgos `CRITICAL` ni `HIGH` (incluidos los generados por el propio Gatekeeper).

La regla está en `verdict.py` como función pura y tiene tests de propiedades (`tests/properties/`).

## Verificado contra el SDK real (firmas, sin credenciales)

Con `google-antigravity` **0.1.24** instalado desde PyPI (2026-11-27): existen `LocalAgentConfig(model=, workspaces=, policies=, capabilities=, system_instructions=)`, `CapabilitiesConfig(enabled_tools=, enable_subagents=)`, `policy.allow(tool, *, when=)`, `policy.deny_all()` y `policy.workspace_only(workspaces)`, y los nombres de herramientas que usan las políticas (`view_file`, `list_directory`, `find_file`, `search_directory`, `run_command`, `finish`). El SDK también ofrece `response_schema` (salida estructurada) y `budget_config` (tope de costo), que todavía no se usan.

## Pendiente de verificar con el SDK real (en ejecución, requiere clave)

- Que `policy.allow(..., when=...)` y `policy.workspace_only(...)` se comporten como se espera con los nombres de herramientas actuales (`view_file`, `list_directory`, `find_file`, `search_directory`, `run_command`).
- El parámetro `model` de `LocalAgentConfig` para `gemini-4-hydrogen` (el único valor aceptado por `--model`).
- Tiempos y costo por auditor en Features reales.

## Desarrollo

```bash
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest
```

## Publicación 0.4.5

La publicación requiere autorización separada: ejecutar la suite y revisión en CI, crear y publicar el tag `v0.4.5`, y actualizar la referencia de la dependencia del consumidor a `sfgf-gatekeeper==0.4.5`. La configuración del modelo también requiere autorización: definir el argumento CI `--model gemini-4-hydrogen` y un secreto/identidad de proveedor autorizado; no se versionan credenciales ni se ejecuta Gate 2 durante la publicación.

## Versiones

Ver [`CHANGELOG.md`](CHANGELOG.md). El `gatekeeper_version` de cada reporte es la versión de este paquete; `0.1.0` corresponde a los reportes emitidos antes de la falla cerrada, la integridad del clean-room y la verificación de referencias.
