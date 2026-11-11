# Especificación de Requisitos — FEAT-001: Demo

## 2. Requisitos Funcionales

### Requisito 1 (`REQ-01`): Totalizar

- **`REQ-01.1` (Event-Driven)**: WHEN se envía una lista de montos, THE Sistema SHALL devolver la suma exacta.
- **`REQ-01.2` (Unwanted Behavior)**: IF algún monto es negativo, THEN THE Sistema SHALL rechazar con 422.

### Requisito 2 (`REQ-02`): Aislamiento

- **`REQ-02.1` (Ubiquitous)**: THE Sistema SHALL filtrar toda consulta por tenant_id.

## 3. No funcionales

- **`REQ-SEC-01.1` (Autorización)**: IF el tenant no coincide, THEN THE Sistema SHALL responder 404.

## 4. Registro de clarificaciones

| ID | Gap | Decisión | Cláusula |
| :---: | :--- | :--- | :---: |
| `CLR-01` | ¿Montos en cero? | Se aceptan | `REQ-01.1` |

## 5. Checklist

- [ ] `REQ-01` (`REQ-01.1`, `REQ-01.2`) — Validado en UAT
