# Changelog

El campo `gatekeeper_version` de cada `validation-report.json` es la versión de este paquete: permite
saber con qué reglas se emitió un veredicto.

## 0.4.5
Cambia la clasificación del reporte a schema 1.3.
- Un auditor obligatorio con error, salida no JSON/inválida o sin resultado se clasifica como `INFRASTRUCTURE_INCIDENT`. Conserva los ítems `MISSING` y no consume ni registra un intento de Gate 2.
- El reporte incluye `classification`; `GATE_2_RESULT` es la única clasificación que puede actualizar `feature-meta.yaml`.
- Los reintentos 429/503 respetan `RetryInfo`/`retry after`, agregan jitter positivo y guardan solo diagnóstico saneado, sin el cuerpo del proveedor.
- Solo `gemini-4-hydrogen` es un valor aceptado por `--model`; el SDK queda fijado exactamente en `google-antigravity==0.1.24`.
- `--max-auditor-input-chars` y `--max-auditor-model-calls` permiten limitar por auditor el tamaño de la entrada y las llamadas al modelo, incluidos los reintentos; sin opciones no cambia el patrón previo.
- Las referencias de pytest admiten métodos dentro de clases (`archivo.py::Clase::test_metodo`).

## 0.4.0
No cambia el criterio del veredicto ni el schema del reporte (1.2). Acota lo que pueden ejecutar los auditores.
- A `pytest` (`uv run pytest ...` y `uv run python -m pytest ...`) los auditores solo pueden pasarle rutas relativas del
  clean-room y banderas de selección y reporte (`-q`, `-v`, `-x`, `-k`, `-m`, `--tb=`, `-r`, `--maxfail=`,
  `--durations=`, `--collect-only`, `--hypothesis-profile=`, `--cov=`, `--cov-report=`, `--cov-fail-under=` y la
  desactivación de un plugin con `-p no:<plugin>`). Se rechazan `-c`, `--config-file`, `--rootdir`, `--confcutdir`, `-o`,
  `--override-ini`, `--import-mode`, `--pyargs`, `--basetemp`, `--junitxml`, la carga de plugins con `-p`, cualquier
  bandera desconocida y las rutas absolutas, con `~` o con `..`. Antes valía cualquier argumento detrás del prefijo.
- El prompt del auditor `spec-only` obliga a recorrer todas las cláusulas una por una, con preguntas por cláusula, por
  propiedad y transversales (precedencia, acceso por objeto, idempotencia, validación, errores, concurrencia,
  definiciones).
- **Límite medido**: ese prompt reforzado **no mejoró** la detección con `gemini-3.5-flash-lite`. En una spec chica con
  5 defectos sembrados detectó los mismos 4 que el prompt anterior (se le escapa la idempotencia de un `POST`); en un
  contrato de 15 a 26 cláusulas con 2 defectos sembrados (una cláusula vaga y una contradicción de códigos) devolvió
  0 hallazgos, aunque el log muestra que leyó `requirements.md`, `design.md` y el steering. Con ese modelo la
  auditoría `spec-only` no es evidencia del Gate 1 en contratos medianos; lo mecánico conviene verificarlo con
  `lint_spec`.
- Sin menciones a productos concretos en el código, los prompts ni la documentación (un test lo vigila).

## 0.3.1
No cambia el criterio del veredicto ni el schema del reporte (1.2). Corrige un falso rechazo del modo `spec-only`.
- En `--mode spec-only` la tarea que recibe el auditor ya no nombra `src/` ni `tests/` (el clean-room de ese modo
  no los trae) y dice que la ausencia de código no es un hallazgo. Antes, un auditor literal rechazaba una spec
  correcta con un CRITICAL «workspace vacío: faltan el código y los tests» (observado con Gemini en la primera
  auditoría spec-only real). El modo completo no cambia.
- Límite conocido: esto elimina un falso rechazo, no mejora la detección. Con `gemini-3.5-flash-lite` el modo
  `spec-only` aprobó una spec con una cláusula vaga y una contradicción de códigos de respuesta sembradas.

## 0.3.0
No cambia el criterio del veredicto ni el schema del reporte (1.2). Agrega control sobre cómo se llama al proveedor.
- `--concurrency N` (por defecto 3): cuántos auditores corren a la vez. Con 1 corren de a uno; sirve con
  límites de pedidos por minuto, como el free tier de Gemini (15 por minuto: tres auditores en paralelo
  recibían 429).
- `--quota-retries N` (por defecto 3): reintenta un auditor con espera creciente (15 s, 30 s, 60 s) si el
  proveedor responde 429 (cuota) o 503 (alta demanda). Un error permanente (clave inválida, SDK ausente) no
  se reintenta. Si se agotan los reintentos, el auditor falla y el Gate rechaza: nunca aprueba por esto.
- Verificado con el SDK real (`google-antigravity` 0.1.24, `gemini-3.5-flash-lite`, free tier): aprueba una
  Feature correcta y rechaza una con fuga de datos que pasaba ruff, mypy y los tests. Los reintentos solo
  están probados con tests: en esas corridas el servicio no devolvió 429.

## 0.2.0

Cambia el comportamiento del Gate: **puede rechazar lo que 0.1.0 aprobaba**. Schema del reporte 1.2.

### Falla cerrada
- Ante cualquier falla propia (clean-room que no se arma, `feature-meta.yaml` ilegible o que no se puede
  actualizar, un chequeo que lanza, un auditor que revienta con cualquier excepción, error interno) el
  resultado es un reporte `REJECTED` con un hallazgo `CRITICAL` (`GK-CLEANROOM`, `GK-META`, `GK-AUDITOR`,
  `GK-INTERNAL`, `PREFLIGHT-*`) y código de salida `1`. Antes: un traceback sin reporte, o un reporte
  `APPROVED` escrito antes de que `meta.py` fallara con `KeyError`.
- Una falla interna (`GK-INTERNAL`) no consume un intento del constructor.
- `feature-meta.yaml` sin `lifecycle` o sin el bloque del Gate 2 se completa; se escribe de forma atómica.
- `feature_id` sale del meta o del nombre de la carpeta (`BUG-001-x` ya no da `BUG-001-`); `UNKNOWN` si no
  hay forma de saberlo. El schema lo admite.
- `--spec` fuera del workspace es un error de uso (código `2`), no un traceback.

### Integridad del clean-room (`GK-INTEGRITY`)
- Huella sha256 del clean-room antes y después de los auditores; si difiere, `REJECTED`, con cualquier
  backend. No cuentan cachés, cobertura ni `uv.lock`.

### Referencias de los auditores (`GK-REFS`)
- Se verifica que cada `implementation_refs` y `test_refs` exista en el clean-room (archivo, rango de
  líneas, test definido por AST). Una cláusula `VERIFIED` sin ninguna referencia también falla.

### Seguridad
- `git` ya no está entre los comandos permitidos a los auditores: el clean-room no tiene `.git` y
  `git diff --no-index <ruta> <ruta>` lee cualquier archivo del runner.

### Prompts
- Ningún prompt promete un control que no existe (los escáneres que corren en el CI, el diff de una
  remediación, `git log`). El auditor `spec-only` arma la tabla de precedencias de las reglas de rechazo.

### Dependencias
- `google-antigravity` 0.1.23 → 0.1.24, acotado a `>=0.1.24,<0.2`. Pruebas de contrato con el SDK.

## 0.1.0

Versión que emitió los reportes del primer ciclo de prueba (schema 1.1). Sin falla cerrada
integral, sin integridad del clean-room ni verificación de referencias.
