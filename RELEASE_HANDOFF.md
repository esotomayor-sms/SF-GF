# Handoff de release local — Gatekeeper 0.4.6

> **Documento histórico.** Describe el estado previo a publicar la 0.4.6. Desde entonces los tags `0.4.6`,
> `0.4.7` y `0.4.8` están publicados en `origin` y `master` está en 0.4.8; lo vigente está en `README.md`
> (tabla de versiones) y `CHANGELOG.md`. Las líneas de abajo («no existe publicación…») ya no son ciertas.

## Estado local

- Base remota: `origin/master` en `942e9626e23ccb00c520eb8582fe7f9ce39b89ea`.
- Cambios de remediación locales: `bbc95f7` y `48523be`.
- Versión propuesta: `0.4.6` (durante el desarrollo se llamó 0.4.5; ver la colisión más abajo).
- Tag propuesto: `0.4.6`. No existe publicación local ni remota de este tag.
- **Colisión de versión:** ya existe un tag `v0.4.5` publicado en el remoto, que apunta a otra
  implementación de la misma remediación (`446cc59`, con una clasificación de incidentes de diseño
  distinto). Por eso esta línea sale como `0.4.6`, y el tag `v0.4.5` no se toca ni se reutiliza.
- Los tags `0.4.1` a `0.4.4` también existen en el remoto y no se mueven. El resultado neto de esas
  ramas (clean-room con `scripts/sfgf`, tolerancia al salto de línea final en las referencias y
  documentación del modelo por defecto) está incorporado en esta línea; ver `CHANGELOG.md`.
- La remediación original (`bbc95f7`, `48523be`) fue revisada con veredicto `APPROVED` y sin
  findings. Los ajustes posteriores de esta rama (clasificación tipada en el veredicto y tope a la
  espera que pide el proveedor) **no pasaron esa revisión**: se verificaron con la suite del
  repositorio, no con una revisión independiente.

La versión 0.4.6 clasifica una auditoría incompleta como
`INFRASTRUCTURE_INCIDENT`. Conserva el reporte `REJECTED` y la evidencia `MISSING`, pero no
registra ni consume un intento de Gate 2. No es una evaluación formal de la Feature.

`GATEKEEPER_MODEL=gemini-4-hydrogen` solo se valida como un ID de modelo Gemini sintácticamente
válido. La disponibilidad y cuota son decisiones del proyecto del proveedor. La configuración no
lee ni consulta credenciales ni presupuesto. Los límites `--max-input-tokens` y
`--max-model-calls` son controles por auditor del SDK, no una garantía del presupuesto de la
cuenta. El SDK fijado no expone `thinking_level`; no se usa ni se afirma que `effortLevel` de Kiro
afecte CI.

## Secuencia futura que requiere autorizaciones separadas

1. Revisar que el árbol local esté limpio, volver a identificar el SHA exacto que se publicaría y
   recibir autorización explícita para el push de esa rama.
2. Publicar la rama autorizada y verificar en `origin` que el SHA remoto coincide con el SHA local
   autorizado.
3. Recibir autorización explícita para crear y publicar el tag inmutable `0.4.6` sobre ese SHA.
   Verificar el tag remoto y su objeto dereferenciado antes de continuar.
4. Solo después de esa verificación, recibir autorización explícita que indique el alcance remoto
   exacto de la variable no secreta (repositorio o environment). Actualizar
   `GATEKEEPER_MODEL=gemini-4-hydrogen` únicamente en ese alcance y verificar su valor por el
   canal de variables, sin leer secretos.
5. Una futura evaluación CI debe ser una acción separada. Esta remediación no ejecuta Gate 2 ni
   Gate 3, y no registra intentos.

No se debe mover, sobrescribir ni recrear ningún tag existente `0.4.0` a `0.4.4`.
