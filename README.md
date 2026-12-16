# sfgf-gatekeeper — Gate 2 clean-room del piloto SF-GF

Validador independiente que audita una Feature construida por Kiro contra su contrato (`requirements.md`, `design.md`, `.kiro/steering/`) usando agentes de **Google Antigravity**, y decide el veredicto con una **regla determinista**.

Vive en un **repositorio separado** del producto: el CI del producto lo instala fijando una versión, y el agente constructor no puede modificarlo.

## Instalación en el CI y versiones publicadas

El CI del producto clona este repositorio **fijando un tag, nunca una rama**: el secreto `GATEKEEPER_REPO` vale `esotomayor-sms/SF-GF-Gatekeeper` y la variable `GATEKEEPER_VERSION` vale el tag. El repositorio se llamaba antes `SF-GF`; GitHub redirige el nombre viejo, pero conviene usar el actual.

| Tag | Esquema del reporte | Qué es |
| :--- | :---: | :--- |
| **`0.4.8`** | 1.3 | **Versión vigente.** Agrega el comando `check-cleanroom`, que arma el mismo clean-room que el Gate 2 y corre ahí los tests sin modelos ni credenciales (ver «Probar el clean-room antes del Gate»). Mismo esquema y mismo comportamiento del Gate que la `0.4.7`. |
| `0.4.7` | 1.3 | El clean-room suma los archivos que lista el mapa de impacto de `design.md` (§2) y que la lista blanca no cubría (por ejemplo, un documento operativo que un test lee), sin configuración por proyecto. Mismo esquema y mismos requisitos que `0.4.6`. |
| `0.4.6` | 1.3 | Clasifica cada corrida con `evaluation_classification` (`FORMAL_EVALUATION` o `INFRASTRUCTURE_INCIDENT`): un incidente de infraestructura no consume un intento del Gate 2. Requiere el tooling de SF-GF **0.8.2 o posterior**. |
| `v0.4.5` | 1.3 (otro) | **No usar.** Es otra implementación de la misma remediación: su reporte lleva un campo `classification` en lugar de `evaluation_classification`, por lo que el tooling de SF-GF 0.8.2 no lo acepta. Se conserva publicado y no se mueve. |
| `0.2.0` a `0.4.4` | 1.2 | Versiones anteriores a la clasificación de incidentes. Con ellas un auditor caído sí gasta un intento. El paquete del tag `0.4.4` declara internamente la versión `0.4.3`, así que sus reportes dicen `0.4.3`. |

Un tooling de SF-GF anterior a 0.8.2 solo entiende el esquema 1.2: con un Gatekeeper `0.4.6`, `0.4.7` o `0.4.8` rechaza el reporte. Actualizá primero el tooling del producto y después la variable `GATEKEEPER_VERSION`.

## Qué corrige respecto de la plantilla original de SF-GF

| Discrepancia detectada en el análisis del framework SF-GF | Corrección |
| :--- | :--- |
| A1 `--hypothesis-max-examples` no existe | El pre-flight usa `--hypothesis-profile=gate` |
| A2 Fail-open (herramienta ausente, timeout, trazabilidad vacía) | Todo error de ejecución es `CRITICAL`; los requisitos esperados salen de `requirements.md` |
| A3 Capacidades por defecto del SDK | Herramientas y políticas **explícitas**: solo lectura, shell con lista blanca, workspace limitado al clean-room |
| A4 Juez y parte / contaminación de contexto | Corre en CI; los auditores reciben una copia por **lista blanca** (sin progreso, resúmenes ni revisiones del constructor) |
| B1 Pre-flight incompleto, sin abortar | Ruff, formato, mypy, arquitectura, tests con cobertura, bandit, pip-audit; si falla, no se invoca a los auditores |
| B2 / B19 Sin validación de schema | Salidas de auditores validadas con Pydantic (reintento si son inválidas) y reporte validado contra JSON Schema 1.3 |
| B3 PARTIAL/MISSING sin hallazgo | Genera hallazgo `CRITICAL` (`GK-TRACE-*`); propiedad PBT débil o faltante genera `HIGH` (`GK-PROP-*`) |
| B4 `--mode spec-only` inexistente | Implementado (auditoría del spec antes del Gate 1) |
| B5 `evaluated_commit: "HEAD"` | SHA real (`git rev-parse HEAD`) o `--commit` |
| B6 Nadie registra intentos | `--update-meta` incrementa `attempts`, registra veredicto y commit, y pasa a `CLIENT_SHOWCASE` o `BLOCKED` |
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
| `--model` / `GATEKEEPER_MODEL` | Modelo de los tres auditores (un ID `gemini-*`). Sin ninguno rige el modelo por defecto del SDK: `gemini-4-hydrogen` con `google-antigravity` 0.1.24 |
| `--extra-allow RUTA[,RUTA…]` / `GATEKEEPER_EXTRA_ALLOW` | Solo para casos excepcionales: suma al clean-room archivos del proyecto que el mapa de impacto no lista (modo `full`). Normalmente no hace falta: ver «Qué entra en el clean-room». No admite rutas absolutas, `..`, symlinks, `.git` ni las carpetas del constructor (`.kiro/specs`, `progress`, `workflow-runs`); una ruta que no existe es un error de uso (`2`) |
| `--skip-preflight` | Solo ensayos: registra un `CRITICAL` y nunca aprueba |
| `--preview-url` | URL para el QA en navegador del auditor funcional |

### Qué entra en el clean-room

El auditor trabaja sobre una copia reducida (lista blanca): `src`, `tests`, `scripts/sfgf`, `.kiro/steering`,
`docs/api/openapi.yaml`, `docs/adr`, `migrations`, `alembic.ini`, `pyproject.toml` y `uv.lock`, más el contrato
(`requirements.md` y `design.md`). Desde `0.4.7` suma también **los archivos que el mapa de impacto de `design.md`
(§2 «Componentes y Archivos Afectados», columna «Ruta del Archivo») lista** y esa lista blanca no cubre. Así un test
que lee un documento operativo no falla en la copia: el diseño aprobado en el Gate 1 ya dice que ese archivo existe.

- Solo archivos regulares que existan, de hasta 256 KiB; no carpetas. Una ruta que no existe se omite: el auditor la
  verá ausente y lo reportará.
- Nunca entra lo del constructor ni lo sensible: `.git`, `.kiro/specs`, `.kiro/progress`, `.kiro/workflow-runs`,
  archivos de entorno, symlinks y rutas fuera del proyecto se omiten con una advertencia en el log, y no rompen la corrida.
- Si el diseño no tiene esa tabla, el clean-room queda como antes. En modo `spec-only` no se copia código.
- El log del Gate registra qué archivos sumó el mapa de impacto.

### Probar el clean-room antes del Gate

```bash
sfgf-gatekeeper check-cleanroom --workspace . --spec .kiro/specs/FEAT-XXX-<slug>
```

Arma el mismo clean-room que el Gate 2 y corre ahí los tests del perfil, sin modelos ni credenciales. El
pre-flight del Gate corre sobre el repositorio completo, donde un archivo que un test lee siempre está; el
auditor, en cambio, trabaja sobre la copia reducida. Si un test falla allí por un archivo o un módulo que existe
en el proyecto, el comando lo nombra. Códigos de salida: `0` pasan · `1` fallan · `2` error de uso. No escribe
nada en el proyecto. Admite `--extra-allow` igual que `run`.

Códigos de salida: `0` APPROVED · `1` REJECTED · `2` error de uso o configuración.

**Falla cerrado.** Una falla del propio Gate (clean-room que no se arma, `feature-meta.yaml` ilegible
o que no se puede actualizar, un chequeo que lanza, un auditor que revienta, un error interno) termina
en un reporte `REJECTED` con un hallazgo `CRITICAL` (`GK-CLEANROOM`, `GK-META`, `GK-AUDITOR`,
`GK-INTERNAL` o `PREFLIGHT-*`) y código `1`; nunca en un traceback ni en un reporte `APPROVED`. Si ni
siquiera se puede escribir el reporte, sale con `1` y un mensaje en stderr. Una falla interna
(`GK-INTERNAL`) no cuenta como intento del constructor. Un `feature-meta.yaml` sin `lifecycle` o sin el
bloque del Gate 2 se completa; si no se puede actualizar con seguridad, no se toca y el reporte lo dice.
`feature_id` puede ser `UNKNOWN` cuando no hay forma de identificar la Feature.

**Contenido del clean-room.** En el modo completo, la lista blanca copia el contrato, `src/`, `tests/`,
`scripts/sfgf` versionado, `.kiro/steering/` y la configuración de build y migraciones. No copia
`docs/` (salvo la especificación OpenAPI y los ADR) ni prosa del constructor. En `spec-only` no copia
código, tests ni scripts. La denylist se aplica después de la copia en ambos modos.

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
- Que el proveedor facture el modelo pedido con `--model` (el pedido ya está verificado: ver «Modelo y presupuesto Antigravity»).
- Tiempos y costo por auditor en Features reales.

## Desarrollo

```bash
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest
```

## Versiones

Ver [`CHANGELOG.md`](CHANGELOG.md) y, arriba, la tabla de tags publicados. El `gatekeeper_version` de cada reporte es la versión de este paquete; `0.1.0` corresponde a los reportes emitidos antes de la falla cerrada, la integridad del clean-room y la verificación de referencias.

## Incidentes de infraestructura y cuota

Un reporte con `evaluation_classification: INFRASTRUCTURE_INCIDENT` (lo decide `evaluate`, igual que el
veredicto, y el informe `.md` lo muestra) no es una evaluación formal de
la Feature. Ocurre cuando falta un auditor obligatorio, éste no produce una salida válida o los
informes funcional o de calidad omiten cláusulas o propiedades esperadas, incluso si por ese motivo
quedan propiedades `MISSING`. El reporte conserva la evidencia y rechaza la corrida, pero
`--update-meta` no llama al registrador del Gate 2 ni incrementa `attempts`.

El backend respeta `RetryInfo.retryDelay` cuando el proveedor lo entrega, usándolo como espera
mínima y agregando solo jitter acotado no negativo. Si pide esperar más de 120 s no se reintenta: el
auditor falla y la corrida queda como incidente. Sin esa señal usa backoff exponencial acotado.
El diagnóstico del reintento contiene solo el auditor, el tipo de espera y la duración, sin
respuestas ni credenciales.

## Modelo y presupuesto Antigravity

La dependencia está fijada exactamente en `google-antigravity==0.1.24`. Se puede seleccionar un ID
sintácticamente válido con `--model` o la variable no secreta `GATEKEEPER_MODEL`; por ejemplo,
`gemini-4-hydrogen`. El Gatekeeper no confirma que ese modelo esté disponible: la disponibilidad y
la cuota dependen del proyecto del proveedor. No usa `effortLevel` de Kiro y no afirma que esa opción
afecte CI. El SDK 0.1.24 no expone `thinking_level` en `LocalAgentConfig`, por lo que no se ofrece.

**Modelo de los auditores** (verificado sin credenciales, 2026-12-10): el backend real, con el modelo como texto (el camino del CI), contra un servidor falso en `127.0.0.1` al que apunta `GOOGLE_GEMINI_BASE_URL`. Con `--model gemini-3.8-flash` el pedido fue `POST /v1beta/models/gemini-3.8-flash:streamGenerateContent`; sin `--model`, `POST /v1beta/models/gemini-4-hydrogen:streamGenerateContent` (`DEFAULT_MODEL` del SDK). `tests/unit/test_sdk_contract.py` fija esa cadena sin red y falla si el SDK cambia su modelo por defecto.

`--max-input-tokens N` y `--max-model-calls N` se pasan al `BudgetConfig` del SDK para **cada
auditor**. Son límites de la ejecución del agente, no una consulta ni una garantía del presupuesto
de la cuenta. Ninguna prueba abre una sesión de agente, lee o imprime credenciales, ni realiza una
llamada al proveedor.
