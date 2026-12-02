# Changelog

El campo `gatekeeper_version` de cada `validation-report.json` es la versión de este paquete: permite
saber con qué reglas se emitió un veredicto.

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

Versión que emitió los reportes del ciclo de prueba `gestion-notebooks` (schema 1.1). Sin falla cerrada
integral, sin integridad del clean-room ni verificación de referencias.
