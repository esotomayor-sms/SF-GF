# Changelog

El campo `gatekeeper_version` de cada `validation-report.json` es la versión de este paquete: permite
saber con qué reglas se emitió un veredicto.

## 0.4.8 (sin publicar)

- Comando `sfgf-gatekeeper check-cleanroom --workspace . --spec .kiro/specs/FEAT-XXX-<slug>`: arma el
  clean-room igual que el Gate (con el mapa de impacto de `design.md` y las rutas de `--extra-allow`) y corre
  ahí el comando de tests del perfil, **sin modelos ni credenciales**. Sale `0` si pasan, `1` si fallan y `2`
  por error de uso. Cuando un test falla por un archivo o un módulo que existe en el proyecto pero no entra al
  clean-room, la salida lo nombra y dice cómo incluirlo (tabla de impacto o `--extra-allow`).
  - Motivo: el pre-flight del Gate corre sobre el repositorio completo y pasa, pero el auditor corre los tests
    en la copia reducida; un archivo ausente solo se descubría en el Gate y gastaba un intento (pasó dos veces
    en un mismo producto). Con este comando se detecta antes y gratis.
  - No escribe nada en el proyecto ni en `feature-meta.yaml`, y no genera reportes. Sin cambios en el
    esquema del reporte (sigue en 1.3).

## 0.4.7

- El clean-room suma los archivos que lista el **mapa de impacto de `design.md`** (§2, columna «Ruta del
  Archivo») y que la lista blanca no cubría. Resuelve el caso de un test del producto que lee un documento
  operativo: en la copia reducida fallaba con `FileNotFoundError` aunque el diseño aprobado lo lista.
  No nombra documentos de ningún producto (la versión 0.4.1 lo hacía y se había dejado afuera al portar a
  0.4.6) y no requiere configuración por proyecto.
  - Solo archivos regulares existentes de hasta 256 KiB, máximo 100; sin carpetas. Una ruta inexistente se
    omite sin ruido; las que no pasan los filtros de seguridad (`.git`, `.kiro/specs`, `.kiro/progress`,
    `.kiro/workflow-runs`, archivos de entorno, symlinks, rutas absolutas, con `..` o fuera del proyecto) se
    omiten con una advertencia y nunca rompen la corrida.
  - Sin la tabla o sin la columna, el clean-room queda como antes. En `spec-only` no se copia código.
  - El log registra los archivos que sumó el mapa. El prompt del auditor lo menciona de forma genérica.
- `--extra-allow RUTA[,RUTA…]` (repetible) y la variable `GATEKEEPER_EXTRA_ALLOW` quedan como salida para
  casos excepcionales (archivos que el mapa no lista). Rechazan con error de uso (exit `2`) las rutas
  absolutas, con `..`, con symlinks, las que abren `.git`, `.kiro/specs`, `.kiro/progress` o
  `.kiro/workflow-runs`, los archivos de entorno y las inexistentes; máximo 50. Solo rigen en modo `full`.
- Sin cambios en el esquema del reporte (sigue en 1.3).

## 0.4.6

Esta versión se llamó 0.4.5 durante su desarrollo. El tag `v0.4.5` ya estaba publicado con otra
implementación de la remediación (la rama `fix/gatekeeper-ci-hydrogen-recreated`), por eso esta
línea sale como 0.4.6: así el campo `gatekeeper_version` de un reporte identifica sin ambigüedad
con qué reglas se emitió.

- Una corrida con un auditor obligatorio fallido o con salida inválida queda clasificada como
  `INFRASTRUCTURE_INCIDENT`: conserva un reporte `REJECTED`, pero no registra ni consume intentos.
  No es una evaluación formal de la Feature.
- Se reconocen referencias pytest a métodos de clase y se exige un terminal `test_*`.
- Los reintentos usan `RetryInfo.retryDelay` con jitter acotado y un diagnóstico no sensible. Si el
  proveedor pide esperar más de 120 s no se reintenta: el auditor falla y la corrida queda como
  incidente, en vez de esperar sin tope.
- `evaluation_classification` es un enum (`EvaluationClassification`) que decide `evaluate`, junto con
  el veredicto, en vez de cadenas sueltas en el reporte y el orquestador. El informe `.md` muestra la
  clasificación y avisa cuando es un incidente.
- El SDK queda fijado en `google-antigravity==0.1.24`. Se exponen límites por auditor de tokens de
  entrada y llamadas al modelo, además de IDs sintácticamente válidos `gemini-*`.
- Incorpora las correcciones de las ramas 0.4.1 a 0.4.4, que no estaban en esta línea (el resultado
  neto, sin repetir su historia de ida y vuelta):
  - Una referencia de implementación puede terminar exactamente en la línea posterior al EOF real
    (los auditores cuentan sobre vistas con salto final). El inicio sigue teniendo que existir, y se
    rechazan los rangos invertidos, las rutas ausentes y los finales posteriores a EOF + 1.
  - El clean-room completo incluye `scripts/sfgf` versionado, para que las herramientas y los tests
    que el auditor realmente recibe no se reporten como ausentes. `spec-only` sigue sin copiar código
    ni scripts, y la denylist se aplica después de la copia.
  - El README documenta `--model` y el modelo por defecto del SDK (`gemini-4-hydrogen` con
    `google-antigravity` 0.1.24), verificado sin credenciales, y un test de contrato falla si el SDK
    lo cambia.
  - **No se incorpora** `docs/uvicorn-command.md` a la lista blanca: es un documento de un producto
    concreto y el Gatekeeper no nombra productos. Un contrato que cite esa guía la verá ausente del
    clean-room.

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
