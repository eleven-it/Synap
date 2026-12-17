# Migración MPR multi-línea — `manage.py mpr_migrar_multilinea`

Reemplaza el procedimiento manual (diagnóstico → backup → pausa → 4 proveedores → verificación → rollback).

## Uso

```bash
# 1) Simulación (default): diagnóstico + precheck + plan. Sesión READ ONLY, cero escrituras.
docker exec Synap_app python manage.py mpr_migrar_multilinea administranet92

# 2) Aplicar, con la carga móvil y la aprobación de partes pausadas:
docker exec Synap_app python manage.py mpr_migrar_multilinea administranet92 \
    --apply --confirmo-ventana --backup-dir /app/backups/mpr_migrar_multilinea

# Reporte en JSON
docker exec Synap_app python manage.py mpr_migrar_multilinea administranet92 --json
```

Códigos de salida: `0` OK · `1` abortado en precheck/ventana/dump (sin cambios de datos) ·
`2` verificación fallida y cantidades restauradas · `3` verificación fallida y rollback incompleto.

## Qué hace

1. **Diagnóstico** (solo lectura): columnas/tablas/índices, partes por estado/origen, renglones que
   tocaría el UPDATE original y el parchado, renglones en riesgo, posible daño de corridas anteriores.
2. **Precheck** (aborta si falla):
   - el proveedor `mpr_maquina_linea_trazabilidad` llama a `backfill_cantidades_parte_linea`
     (bytecode) y esa función, ejecutada contra tablas TEMPORARY, completa solo el aprobado legacy y
     no toca borrador/pendiente;
   - permisos MySQL: SELECT, INSERT, UPDATE, CREATE, ALTER, INDEX, CREATE TEMPORARY TABLES;
   - `mysqldump` disponible; `--apply` exige `--confirmo-ventana`.
3. **Snapshot** `snap_mpr_parte_<ts>` y `snap_mpr_parte_linea_<ts>` (CREATE LIKE + INSERT SELECT,
   compatible con GTID) y **mysqldump** de todas las `mpr_*` + snapshots (archivo 0600). Si el dump falla, aborta.
   Si `mysqldump` (p. ej. `mariadb-dump`) falla porque exige TLS y el servidor no lo soporta
   (error 2026 / "TLS/SSL error" / "SSL is required, but the server does not support it"), borra la
   salida parcial y reintenta una vez desactivando SSL: `--skip-ssl` para mariadb-dump / MySQL 5.7,
   `--ssl-mode=DISABLED` para Oracle MySQL 8+. Si el binario rechaza ese flag, prueba el otro.
   El reporte indica `ssl_fallback`. Cualquier otro error del dump aborta sin reintentar.
4. **Control de ventana**: si entre el snapshot y el fin del dump cambió algo en `mpr_parte` /
   `mpr_parte_linea`, aborta antes de migrar.
5. **Proveedores** en orden: `mpr_core_tables` → `mpr_maquina_linea_trazabilidad` →
   `mpr_roster_multi_turno` → `mpr_roster_lineas_apoyo`.
6. **Verificación** contra el snapshot: solo pueden cambiar las cantidades de los renglones del backfill
   esperado, con el valor de `cantidad`, y el conteo tiene que coincidir con `backfill_rows` del
   proveedor. Partes/renglones nuevos, borrados o editados durante la corrida hacen fallar la verificación.
7. **Rollback automático** de `cantidad_declarada`/`cantidad_aprobada` desde el snapshot en una
   transacción (con control optimista). No revierte renglones de partes que cambiaron de estado en
   paralelo: los lista para revisión manual. El DDL solo se revierte con el dump (el reporte indica cómo).

## Por qué no hay un "modo mantenimiento"

Synap no tiene hoy un flag que bloquee la carga móvil y la aprobación de partes. Agregarlo implica tocar
todas las rutas de escritura de partes (móvil, planilla, aprobación, ajustes, comandos de reversión) y
desplegarlo antes de la migración. En su lugar el comando **exige** `--confirmo-ventana` y **detecta**
cualquier escritura concurrente comparando contra el snapshot (antes de migrar y al verificar); si la
detecta, aborta o revierte. También toma un `GET_LOCK` para que no corran dos instancias a la vez.
