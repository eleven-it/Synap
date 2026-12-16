# -*- coding: utf-8 -*-
"""
Catálogo único de migraciones de esquema MySQL (bases AdministraNET / VB6).

**Importante:** cualquier nuevo campo o ALTER requerido por Synap debe añadirse aquí
(ver `.cursorrules` y `docs/general/HERRAMIENTA_GLOBAL_MIGRACION_ESQUEMA_MYSQL.md`).

Las funciones reciben una conexión MySQL del pool (``get_connection``) y hacen ``commit``
cuando aplican cambios.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

from .helpers import (
    columna_existe,
    columna_primary_key,
    es_nombre_logico_id_lista_detalle,
    fk_existe,
    indice_existe,
    mensaje_final,
    nombre_tabla_real,
    resultado_vacio,
)

logger = logging.getLogger(__name__)


def _append_migration(
    applied: List[str],
    failed: List[str],
    ok: bool,
    descripcion: str,
    err: str = "",
) -> None:
    if ok:
        applied.append(descripcion)
    else:
        failed.append(f"{descripcion}: {err}" if err else descripcion)


# ---------------------------------------------------------------------------
# Tienda Nube ↔ AdministraNET (columnas de vínculo en tablas legacy)
# ---------------------------------------------------------------------------


def run_tiendanube_integration_mysql(conn) -> Dict[str, Any]:
    """
    Columnas de integración Tiendanube en tablas legacy compartidas con VB6.

    - ``cliente.id_tiendanube``, ``articulo.id_tiendanube``
    - ``comp_ped.id_tiendanube`` (vínculo pedido ↔ orden TN)
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        if not columna_existe(cursor, "cliente", "id_tiendanube"):
            cursor.execute(
                'ALTER TABLE cliente ADD COLUMN id_tiendanube BIGINT NULL COMMENT "ID del cliente en Tiendanube"'
            )
            _append_migration(applied, failed, True, "cliente.id_tiendanube")
        if not columna_existe(cursor, "articulo", "id_tiendanube"):
            cursor.execute(
                'ALTER TABLE articulo ADD COLUMN id_tiendanube BIGINT NULL COMMENT "ID del producto en Tiendanube"'
            )
            _append_migration(applied, failed, True, "articulo.id_tiendanube")
        if not columna_existe(cursor, "comp_ped", "id_tiendanube"):
            cursor.execute(
                'ALTER TABLE comp_ped ADD COLUMN id_tiendanube BIGINT NULL '
                'COMMENT "ID de la orden en Tiendanube"'
            )
            _append_migration(applied, failed, True, "comp_ped.id_tiendanube")
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_tiendanube_integration_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    msg = mensaje_final(applied, failed)
    return {
        "success": len(failed) == 0,
        "message": msg,
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# MPR — deposito.suma_stock, deposito.tipo_mpr, articulo.stock_reserva
# (docs/mpr/SCHEMA_MPR_ADMINISTRANET92.md, docs/mpr/sql/ALTER_deposito_tipo_mpr.sql)
# ---------------------------------------------------------------------------


def run_mpr_deposito_articulo_mysql(conn) -> Dict[str, Any]:
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        tbl_dep = nombre_tabla_real(cursor, "deposito")
        if tbl_dep:
            tdep = tbl_dep.replace("`", "``")
            if not columna_existe(cursor, tbl_dep, "suma_stock"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN suma_stock VARCHAR(2) DEFAULT 'Si'".format(tdep)
                )
                _append_migration(applied, failed, True, f"{tbl_dep}.suma_stock")
            if not columna_existe(cursor, tbl_dep, "tipo_mpr"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN tipo_mpr VARCHAR(20) NULL "
                    "COMMENT 'Uso MPR: Produccion, SemiElaborado, Terminado, Scrap, 2daSeleccion, Planchado'".format(
                        tdep
                    )
                )
                _append_migration(applied, failed, True, f"{tbl_dep}.tipo_mpr")
            # Etapas productivas del pipeline deben sumar al Total del tablero
            tipos_suma = ("Produccion", "2daSeleccion", "SemiElaborado", "Terminado")
            tipos_ph = ",".join(["%s"] * len(tipos_suma))
            cursor.execute(
                f"UPDATE `{tdep}` SET suma_stock = 'Si' "
                f"WHERE tipo_mpr IN ({tipos_ph}) "
                f"AND COALESCE(anulado, 'No') = 'No' "
                f"AND COALESCE(suma_stock, 'No') <> 'Si'",
                list(tipos_suma),
            )
            if cursor.rowcount:
                _append_migration(
                    applied,
                    failed,
                    True,
                    f"{tbl_dep}.suma_stock normalizado en {cursor.rowcount} depósito(s) MPR",
                )

        tbl_art = nombre_tabla_real(cursor, "articulo")
        if tbl_art and not columna_existe(cursor, tbl_art, "stock_reserva"):
            cursor.execute(
                "ALTER TABLE `{}` ADD COLUMN stock_reserva DECIMAL(15,2) DEFAULT NULL".format(
                    tbl_art.replace("`", "``")
                )
            )
            _append_migration(applied, failed, True, f"{tbl_art}.stock_reserva")

        # Índice para query pivote del tablero de producción (Etapa 2)
        tbl_sd = nombre_tabla_real(cursor, "stock_deposito")
        if tbl_sd:
            tsd = tbl_sd.replace("`", "``")
            if not indice_existe(cursor, tbl_sd, "idx_sd_art_dep"):
                cursor.execute(
                    "CREATE INDEX `idx_sd_art_dep` ON `{}`(id_articulo, id_deposito)".format(tsd)
                )
                _append_migration(applied, failed, True, "idx_sd_art_dep en stock_deposito")
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_mpr_deposito_articulo_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# MPR — tabla lista_produccion_agrupada (creación + columnas Synap)
# (docs/mpr/SCHEMA_MPR_ADMINISTRANET92.md, docs/mpr/sql/alter_lista_produccion_agrupada_*.sql)
# ---------------------------------------------------------------------------


# --- Proveedores OPT legacy (lista_produccion_*): retirados de PROVIDER_REGISTRY ---
# Las funciones siguen disponibles para CLI de emergencia (apply_alter_detalle_trazabilidad, etc.).
# Ver docs/mpr/PLAN_MIGRACION_MPR_MYSQL_FUENTE_UNICA.md (deprecación OPT/OPP).


def run_mpr_lista_produccion_agrupada_mysql(conn) -> Dict[str, Any]:
    """
    Garantiza la existencia de ``lista_produccion_agrupada`` y columnas usadas por MPR/Synap.

    - Si no existe la tabla ``articulo`` (catálogo AdministraNET), no se puede continuar:
      Synap no crea esa tabla desde aquí.
    - Si no existe ``lista_produccion_agrupada``, la crea con estructura alineada a administranet92.
    - Si ya existe, añade columnas opcionales que falten (OPT, OPA, fecha objetivo, etc.).
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        tbl_art = nombre_tabla_real(cursor, "articulo")
        if not tbl_art:
            msg = (
                "No existe la tabla «articulo» (catálogo base AdministraNET). "
                "Synap no puede crearla desde esta herramienta; use una base de empresa con datos ERP."
            )
            return {
                "success": False,
                "message": msg,
                "migrations_applied": [],
                "migrations_failed": [msg],
            }

        tbl_lpa = nombre_tabla_real(cursor, "lista_produccion_agrupada")
        if not tbl_lpa:
            cursor.execute(
                """
                CREATE TABLE lista_produccion_agrupada (
                    id_lista_produccion BIGINT NOT NULL AUTO_INCREMENT,
                    id_articulo BIGINT NOT NULL COMMENT 'articulo.IDArt',
                    cantidad_pedida DOUBLE(15,2) NOT NULL DEFAULT 0,
                    cantidad_pendiente_prod DOUBLE(15,2) NOT NULL DEFAULT 0,
                    cantidad_fabricada_acumulada DOUBLE NULL DEFAULT 0 COMMENT 'Acumulado OPA / armado',
                    cantidad_asignada_opt INT NULL DEFAULT NULL COMMENT 'Cantidad asignada al crear OPT',
                    id_usuario INT NULL DEFAULT NULL,
                    en_proceso_produccion VARCHAR(2) NOT NULL DEFAULT 'No',
                    fecha_objetivo DATE NULL DEFAULT NULL,
                    id_deposito_produccion INT NULL DEFAULT NULL,
                    prioridad INT NULL DEFAULT NULL,
                    id_opt BIGINT NULL DEFAULT NULL,
                    codigo_movimiento_opt INT NULL DEFAULT NULL COMMENT 'Negativo placeholder hasta liberar OPT',
                    id_operario_opt INT NULL DEFAULT NULL COMMENT 'sue_abm_empleado',
                    PRIMARY KEY (id_lista_produccion),
                    KEY idx_lpa_id_articulo (id_articulo),
                    KEY idx_lpa_en_proceso (en_proceso_produccion)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Demanda de producción agrupada por artículo (MPR/Synap)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE lista_produccion_agrupada")
            tbl_lpa = nombre_tabla_real(cursor, "lista_produccion_agrupada") or "lista_produccion_agrupada"
        else:
            tbl_lpa = tbl_lpa

        tq = tbl_lpa.replace("`", "``")

        def add_col(name: str, ddl: str) -> None:
            if not columna_existe(cursor, tbl_lpa, name):
                cursor.execute("ALTER TABLE `{}` ADD COLUMN {} {}".format(tq, name, ddl))
                _append_migration(applied, failed, True, f"{tbl_lpa}.{name}")

        # Columnas documentadas en SCHEMA_MPR y scripts sql/ (idempotentes)
        add_col("cantidad_fabricada_acumulada", "DOUBLE NULL DEFAULT 0 COMMENT 'Acumulado OPA'")
        add_col("cantidad_asignada_opt", "INT NULL DEFAULT NULL")
        add_col("fecha_objetivo", "DATE NULL DEFAULT NULL")
        add_col("id_deposito_produccion", "INT NULL DEFAULT NULL")
        add_col("prioridad", "INT NULL DEFAULT NULL")
        add_col("id_opt", "BIGINT NULL DEFAULT NULL")
        add_col("codigo_movimiento_opt", "INT NULL DEFAULT NULL")
        add_col("id_operario_opt", "INT NULL DEFAULT NULL")

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_mpr_lista_produccion_agrupada_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# MPR — tabla lista_produccion_detalle (creación + columnas Synap)
# (docs/mpr/SCHEMA_MPR_ADMINISTRANET92.md §2.6, actualizar_pedidos_produccion en mpr/services.py)
# ---------------------------------------------------------------------------


def _mpr_drop_fk_detalle_codigo_pedido_a_comp_ped_si_existe(cursor, tbl_detalle: str) -> List[str]:
    """
    Si existe una FK desde lista_produccion_detalle.codigo_movimiento_pedido hacia comp_ped,
    la elimina: Synap usa codigo_movimiento_pedido = 0 para demanda por reserva (no hay fila en comp_ped).

    Idempotente; no falla si no hay FK o si information_schema no devuelve coincidencias.
    """
    applied: List[str] = []
    tbl_cp = nombre_tabla_real(cursor, "comp_ped")
    if not tbl_detalle or not tbl_cp:
        return applied
    tq = tbl_detalle.replace("`", "``")
    try:
        cursor.execute(
            """
            SELECT DISTINCT kcu.CONSTRAINT_NAME
            FROM information_schema.KEY_COLUMN_USAGE kcu
            WHERE kcu.TABLE_SCHEMA = DATABASE()
              AND kcu.TABLE_NAME = %s
              AND kcu.COLUMN_NAME = 'codigo_movimiento_pedido'
              AND kcu.REFERENCED_TABLE_SCHEMA = DATABASE()
              AND LOWER(kcu.REFERENCED_TABLE_NAME) = LOWER(%s)
            """,
            (tbl_detalle, tbl_cp),
        )
        for fk_row in cursor.fetchall() or []:
            fk_name = (fk_row[0] or "").strip() if fk_row and fk_row[0] else ""
            if not fk_name:
                continue
            fn = fk_name.replace("`", "``")
            cursor.execute("ALTER TABLE `{}` DROP FOREIGN KEY `{}`".format(tq, fn))
            applied.append(f"DROP FOREIGN KEY `{fk_name}` en {tbl_detalle} (codigo_movimiento_pedido → {tbl_cp})")
    except Exception as e:
        logger.warning("_mpr_drop_fk_detalle_codigo_pedido_a_comp_ped_si_existe: %s", e)
    return applied


def run_mpr_lista_produccion_detalle_mysql(conn) -> Dict[str, Any]:
    """
    Garantiza la existencia de ``lista_produccion_detalle`` para «Actualizar» pedidos y la ventana Pack.

    Requiere ``articulo`` y ``lista_produccion_agrupada`` (ejecutar antes el proveedor
    ``mpr_lista_produccion_agrupada`` si hace falta). La FK explícita hacia agrupada la añade
    el proveedor ``mpr_lista_produccion_trazabilidad`` si aún no existe.
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        tbl_art = nombre_tabla_real(cursor, "articulo")
        tbl_agr = nombre_tabla_real(cursor, "lista_produccion_agrupada")
        if not tbl_art:
            msg = (
                "No existe la tabla «articulo». Synap no puede crearla desde esta herramienta."
            )
            return {
                "success": False,
                "message": msg,
                "migrations_applied": [],
                "migrations_failed": [msg],
            }
        if not tbl_agr:
            msg = (
                "No existe «lista_produccion_agrupada». Ejecute antes el proveedor "
                "«MPR — tabla lista_produccion_agrupada» y vuelva a intentar."
            )
            return {
                "success": False,
                "message": msg,
                "migrations_applied": [],
                "migrations_failed": [msg],
            }

        tbl_det = nombre_tabla_real(cursor, "lista_produccion_detalle")
        if not tbl_det:
            cursor.execute(
                """
                CREATE TABLE lista_produccion_detalle (
                    id_lista_detalle BIGINT NOT NULL AUTO_INCREMENT,
                    id_lista_produccion BIGINT NULL DEFAULT NULL COMMENT 'lista_produccion_agrupada.id_lista_produccion',
                    codigo_movimiento_pedido INT NOT NULL COMMENT 'comp_ped.CodigoMovimiento; 0 = demanda sintética por reserva',
                    id_articulo INT NOT NULL COMMENT 'articulo.IDArt',
                    cantidad_pedida DOUBLE(15,2) NOT NULL DEFAULT 0,
                    cantidad_pendiente_prod DOUBLE(15,2) NOT NULL DEFAULT 0,
                    origen_demanda VARCHAR(16) NULL DEFAULT NULL COMMENT 'PEDIDO|RESERVA',
                    id_usuario INT NULL DEFAULT NULL,
                    en_proceso_produccion VARCHAR(2) NOT NULL DEFAULT 'No',
                    Fecha DATE NULL DEFAULT NULL,
                    id_operario_opt INT NULL DEFAULT NULL COMMENT 'sue_abm_empleado',
                    PRIMARY KEY (id_lista_detalle),
                    KEY idx_lpd_ped_art (codigo_movimiento_pedido, id_articulo),
                    KEY idx_lpd_id_lista_prod (id_lista_produccion)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Detalle pedido–artículo para producción (MPR/Synap)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE lista_produccion_detalle")
        else:
            tq = tbl_det.replace("`", "``")
            for name, ddl in (
                ("id_lista_produccion", "BIGINT NULL DEFAULT NULL"),
                ("Fecha", "DATE NULL DEFAULT NULL"),
                ("id_usuario", "INT NULL DEFAULT NULL"),
                ("id_operario_opt", "INT NULL DEFAULT NULL"),
                ("origen_demanda", "VARCHAR(16) NULL DEFAULT NULL COMMENT 'PEDIDO|RESERVA'"),
            ):
                if not columna_existe(cursor, tbl_det, name):
                    cursor.execute("ALTER TABLE `{}` ADD COLUMN {} {}".format(tq, name, ddl))
                    _append_migration(applied, failed, True, f"{tbl_det}.{name}")
            for msg in _mpr_drop_fk_detalle_codigo_pedido_a_comp_ped_si_existe(cursor, tbl_det):
                _append_migration(applied, failed, True, msg)

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_mpr_lista_produccion_detalle_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# MPR — trazabilidad lista_produccion_detalle
# (docs/mpr/sql/alter_lista_produccion_detalle_trazabilidad.sql)
# ---------------------------------------------------------------------------


def run_mpr_lista_produccion_detalle_trazabilidad_mysql(conn) -> Dict[str, Any]:
    """
    Ajusta columnas y FK en ``lista_produccion_detalle`` respecto de
    ``lista_produccion_agrupada``. Puede ser destructivo si hay datos inconsistentes;
    en entornos reales ejecutar con backup y ventana de mantenimiento.
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        tbl_detalle = nombre_tabla_real(cursor, "lista_produccion_detalle")
        tbl_agrupada = nombre_tabla_real(cursor, "lista_produccion_agrupada")
        if not tbl_detalle or not tbl_agrupada:
            msg = "Faltan tablas lista_produccion_detalle o lista_produccion_agrupada; omitido."
            cursor.close()
            return {
                "success": True,
                "message": msg,
                "migrations_applied": [],
                "migrations_failed": [],
            }

        tiene_id_lista_produccion = columna_existe(cursor, tbl_detalle, "id_lista_produccion")
        tiene_id_lista_detalle = columna_existe(cursor, tbl_detalle, "id_lista_detalle")
        logger.info(
            "MPR trazabilidad detalle: inicio tabla=%s agrupada=%s id_lista_produccion=%s id_lista_detalle=%s",
            tbl_detalle,
            tbl_agrupada,
            tiene_id_lista_produccion,
            tiene_id_lista_detalle,
        )

        conn.autocommit(False)
        try:
            if tiene_id_lista_produccion and not tiene_id_lista_detalle:
                cursor.execute(
                    "SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = 'id_lista_produccion' "
                    "AND REFERENCED_TABLE_NAME IS NOT NULL LIMIT 1",
                    (tbl_detalle,),
                )
                row = cursor.fetchone()
                fk_name = (row[0] if row and row[0] else "").strip() if row else None
                if fk_name:
                    logger.info(
                        "MPR trazabilidad detalle: ejecutando DROP FOREIGN KEY %s en %s (puede esperar bloqueos MDL)",
                        fk_name,
                        tbl_detalle,
                    )
                    cursor.execute(
                        "ALTER TABLE `{}` DROP FOREIGN KEY `{}`".format(
                            tbl_detalle.replace("`", "``"), fk_name.replace("`", "``")
                        )
                    )
                    applied.append("DROP FK id_lista_produccion en detalle")
                logger.info(
                    "MPR trazabilidad detalle: ejecutando CHANGE COLUMN id_lista_produccion → id_lista_detalle en %s "
                    "(operación larga en tablas grandes; sin error en log = aún en curso o esperando bloqueo)",
                    tbl_detalle,
                )
                cursor.execute(
                    "ALTER TABLE `{}` CHANGE COLUMN id_lista_produccion id_lista_detalle BIGINT NOT NULL AUTO_INCREMENT".format(
                        tbl_detalle.replace("`", "``")
                    )
                )
                applied.append("Renombrar id_lista_produccion → id_lista_detalle")
                tiene_id_lista_produccion = False

            if not columna_existe(cursor, tbl_detalle, "id_lista_produccion"):
                after_clause = (
                    " AFTER id_lista_detalle" if columna_existe(cursor, tbl_detalle, "id_lista_detalle") else ""
                )
                logger.info("MPR trazabilidad detalle: ADD COLUMN id_lista_produccion en %s", tbl_detalle)
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN id_lista_produccion BIGINT NULL DEFAULT NULL{}".format(
                        tbl_detalle.replace("`", "``"), after_clause
                    )
                )
                applied.append("Añadir id_lista_produccion en detalle")

            fk_name = "fk_detalle_agrupada_lista_produccion"
            if not fk_existe(cursor, tbl_detalle, fk_name):
                logger.info("MPR trazabilidad detalle: ADD CONSTRAINT %s en %s", fk_name, tbl_detalle)
                cursor.execute(
                    "ALTER TABLE `{det}` ADD CONSTRAINT `{fk}` FOREIGN KEY (id_lista_produccion) "
                    "REFERENCES `{agr}`(id_lista_produccion)".format(
                        det=tbl_detalle.replace("`", "``"),
                        fk=fk_name,
                        agr=tbl_agrupada.replace("`", "``"),
                    )
                )
                applied.append("FK " + fk_name)

            idx_name = "idx_detalle_id_lista_produccion"
            if not indice_existe(cursor, tbl_detalle, idx_name):
                logger.info("MPR trazabilidad detalle: CREATE INDEX %s en %s", idx_name, tbl_detalle)
                cursor.execute(
                    "CREATE INDEX `{}` ON `{}`(id_lista_produccion)".format(
                        idx_name, tbl_detalle.replace("`", "``")
                    )
                )
                applied.append("Índice " + idx_name)

            conn.commit()
        except Exception as inner:
            conn.rollback()
            raise inner
    except Exception as e:
        logger.exception("run_mpr_lista_produccion_detalle_trazabilidad_mysql: %s", e)
        failed.append(str(e))
    finally:
        conn.autocommit(True)
        cursor.close()

    logger.info(
        "MPR trazabilidad detalle: fin success=%s applied=%s failed=%s",
        len(failed) == 0,
        applied,
        failed,
    )
    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# Objetivos de venta (Synap → tabla legacy por cliente / período)
# ---------------------------------------------------------------------------


def run_viajantes_objetivos_ventas_mysql(conn) -> Dict[str, Any]:
    """
    Crea ``viajantes_objetivos_ventas`` y ``viajantes_objetivos_periodo`` si no existen,
    y añade ``id_periodo`` en el detalle cuando falte (cabecera de intervalo + anulado Si/No).

    Ver docs/general/tablas/viajantes_objetivos_ventas.md y docs/reports/SPEC_INFORME_OBJETIVOS_VENTAS_BO.md.
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = DATABASE() AND table_name = 'viajantes_objetivos_ventas'
            """
        )
        row = cursor.fetchone()
        exists = row and int(row[0] or 0) > 0
        if not exists:
            cursor.execute(
                """
                CREATE TABLE viajantes_objetivos_ventas (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    Codigo INT NOT NULL COMMENT 'cliente.Codigo',
                    CodViajante INT NOT NULL COMMENT 'Snapshot viajante al guardar',
                    id_periodo BIGINT NULL COMMENT 'viajantes_objetivos_periodo.id',
                    fecha_desde DATE NOT NULL,
                    fecha_hasta DATE NOT NULL,
                    objetivo DECIMAL(15, 2) NOT NULL DEFAULT 0.00,
                    PRIMARY KEY (id),
                    INDEX idx_vov_cliente (Codigo),
                    INDEX idx_vov_viajante (CodViajante),
                    INDEX idx_vov_periodo_id (id_periodo),
                    INDEX idx_vov_periodo (fecha_desde, fecha_hasta)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Objetivos de venta por cliente y período (Synap + AdministraNET)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE viajantes_objetivos_ventas")
        else:
            _append_migration(applied, failed, True, "viajantes_objetivos_ventas ya existe (omitido)")

        cursor.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = DATABASE() AND table_name = 'viajantes_objetivos_periodo'
            """
        )
        row_p = cursor.fetchone()
        exists_p = row_p and int(row_p[0] or 0) > 0
        if not exists_p:
            cursor.execute(
                """
                CREATE TABLE viajantes_objetivos_periodo (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    fecha_desde DATE NOT NULL,
                    fecha_hasta DATE NOT NULL,
                    descripcion VARCHAR(120) NOT NULL DEFAULT '-'
                        COMMENT 'Etiqueta del período (ej. mes y año); "-" si no se informa',
                    anulado VARCHAR(3) NOT NULL DEFAULT 'No' COMMENT 'Si / No (paridad AdministraNET)',
                    PRIMARY KEY (id),
                    INDEX idx_vop_fechas (fecha_desde, fecha_hasta),
                    INDEX idx_vop_anulado (anulado)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Cabecera de intervalo para objetivos de venta (Synap)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE viajantes_objetivos_periodo")
        else:
            _append_migration(applied, failed, True, "viajantes_objetivos_periodo ya existe (omitido)")

        tbl_vop = nombre_tabla_real(cursor, "viajantes_objetivos_periodo")
        if tbl_vop and not columna_existe(cursor, tbl_vop, "descripcion"):
            cursor.execute(
                """
                ALTER TABLE `{}`
                ADD COLUMN descripcion VARCHAR(120) NOT NULL DEFAULT '-'
                    COMMENT 'Etiqueta del período (ej. mes y año); "-" si no se informa'
                AFTER fecha_hasta
                """.format(
                    tbl_vop.replace("`", "``"),
                )
            )
            _append_migration(applied, failed, True, f"ALTER TABLE {tbl_vop} ADD descripcion")

        tbl_vov = nombre_tabla_real(cursor, "viajantes_objetivos_ventas")
        if tbl_vov and not columna_existe(cursor, tbl_vov, "id_periodo"):
            cursor.execute(
                """
                ALTER TABLE `{}`
                ADD COLUMN id_periodo BIGINT NULL COMMENT 'viajantes_objetivos_periodo.id' AFTER CodViajante
                """.format(
                    tbl_vov.replace("`", "``"),
                )
            )
            _append_migration(applied, failed, True, f"ALTER TABLE {tbl_vov} ADD id_periodo")
            if not indice_existe(cursor, tbl_vov, "idx_vov_periodo_id"):
                cursor.execute(
                    "CREATE INDEX idx_vov_periodo_id ON `{}` (id_periodo)".format(
                        tbl_vov.replace("`", "``"),
                    )
                )
                _append_migration(applied, failed, True, f"CREATE INDEX idx_vov_periodo_id en {tbl_vov}")

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_viajantes_objetivos_ventas_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# Self-checkout (tablas por empresa en MySQL)
# (self_checkout/sql/001_self_checkout_tables.sql; columnas 003/005)
# ---------------------------------------------------------------------------


def _sc_sql_strip_leading_comments(stmt: str) -> str:
    lines = stmt.split("\n")
    for _i, line in enumerate(lines):
        s = line.strip()
        if s and not s.startswith("--"):
            return "\n".join(lines[_i:]).strip()
    return ""


def _split_sql_statements(sql_content: str) -> List[str]:
    """Separa sentencias SQL sin cortar delimitadores dentro de literales o comentarios."""
    statements: List[str] = []
    current: List[str] = []
    quote: str | None = None
    in_line_comment = False
    in_block_comment = False
    index = 0

    while index < len(sql_content):
        char = sql_content[index]
        next_char = sql_content[index + 1] if index + 1 < len(sql_content) else ""

        if in_line_comment:
            current.append(char)
            if char in "\r\n":
                in_line_comment = False
            index += 1
            continue

        if in_block_comment:
            current.append(char)
            if char == "*" and next_char == "/":
                current.append(next_char)
                index += 2
                in_block_comment = False
                continue
            index += 1
            continue

        if quote:
            current.append(char)
            if char == "\\" and next_char:
                current.append(next_char)
                index += 2
                continue
            if char == quote:
                if next_char == quote:
                    current.append(next_char)
                    index += 2
                    continue
                quote = None
            index += 1
            continue

        if char in ("'", '"', "`"):
            quote = char
            current.append(char)
        elif char == "-" and next_char == "-" and (
            index + 2 >= len(sql_content) or sql_content[index + 2].isspace()
        ):
            current.extend((char, next_char))
            index += 1
            in_line_comment = True
        elif char == "/" and next_char == "*":
            current.extend((char, next_char))
            index += 1
            in_block_comment = True
        elif char == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(char)
        index += 1

    statement = "".join(current).strip()
    if statement:
        statements.append(statement)
    return statements


def run_mpr_core_tables_mysql(conn) -> Dict[str, Any]:
    """
    Crea tablas ``mpr_*`` (config, turnos, envíos, partes, transiciones, armado) si no existen.

    Equivalente a ``manage.py apply_mpr_core_tables``. Idempotente.
    """
    from django.apps import apps

    applied: List[str] = []
    failed: List[str] = []
    try:
        app_path = Path(apps.get_app_config("mpr").path)
    except LookupError:
        msg = "La app Django «mpr» no está instalada."
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    sql_path = app_path / "sql" / "001_mpr_core_tables.sql"
    if not sql_path.is_file():
        msg = f"No se encontró el archivo {sql_path}"
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    cursor = conn.cursor()
    try:
        sql_content = sql_path.read_text(encoding="utf-8")
        raw_statements = _split_sql_statements(sql_content)
        statements: List[str] = []
        for stmt in raw_statements:
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                statements.append(stmt)

        for stmt in statements:
            cursor.execute(stmt)
        _append_migration(applied, failed, True, "DDL MPR core (001_mpr_core_tables.sql)")

        tbl_ep = nombre_tabla_real(cursor, "mpr_envio_produccion")
        if tbl_ep:
            tep = tbl_ep.replace("`", "``")
            if not columna_existe(cursor, tbl_ep, "anulado_en"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN anulado_en DATETIME NULL "
                    "COMMENT 'Timestamp anulación supervisor'".format(tep)
                )
                _append_migration(applied, failed, True, f"{tbl_ep}.anulado_en")
            if not columna_existe(cursor, tbl_ep, "id_usuario_anula"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN id_usuario_anula INT NULL "
                    "COMMENT 'Usuario que anuló el envío'".format(tep)
                )
                _append_migration(applied, failed, True, f"{tbl_ep}.id_usuario_anula")
            if not columna_existe(cursor, tbl_ep, "uuid_lote"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN uuid_lote CHAR(36) NULL "
                    "COMMENT 'Agrupa líneas del mismo envío desde tablero'".format(tep)
                )
                _append_migration(applied, failed, True, f"{tbl_ep}.uuid_lote")
            if not indice_existe(cursor, tbl_ep, "idx_mpr_ep_lote"):
                cursor.execute(
                    "CREATE INDEX `idx_mpr_ep_lote` ON `{}`(uuid_lote)".format(tep)
                )
                _append_migration(applied, failed, True, f"idx_mpr_ep_lote en {tbl_ep}")

        tbl_tl = nombre_tabla_real(cursor, "mpr_transicion_lote")
        if tbl_tl:
            ttl = tbl_tl.replace("`", "``")
            for col, ddl in (
                (
                    "id_operario",
                    "INT NULL COMMENT 'Operario que fabricó (no el clasificador)'",
                ),
                (
                    "operario_nombre",
                    "VARCHAR(255) NOT NULL DEFAULT '-' "
                    "COMMENT 'Snapshot nombre operario fabricante'",
                ),
                (
                    "fecha_produccion",
                    "DATE NULL COMMENT 'Fecha de carga del parte/clasificación'",
                ),
                (
                    "id_mpr_turno",
                    "BIGINT NULL COMMENT 'Turno de producción del parte/clasificación'",
                ),
                (
                    "cantidad_extra",
                    "DECIMAL(15,2) NOT NULL DEFAULT 0 "
                    "COMMENT 'Unidades clasificadas por encima del remanente atribuible del parte'",
                ),
            ):
                if not columna_existe(cursor, tbl_tl, col):
                    cursor.execute(
                        "ALTER TABLE `{}` ADD COLUMN {} {}".format(ttl, col, ddl)
                    )
                    _append_migration(applied, failed, True, f"{tbl_tl}.{col}")
            if not indice_existe(cursor, tbl_tl, "idx_mpr_tl_fecha_turno_art_op"):
                cursor.execute(
                    "CREATE INDEX `idx_mpr_tl_fecha_turno_art_op` ON `{}` "
                    "(fecha_produccion, id_mpr_turno, id_articulo, id_operario)".format(ttl)
                )
                _append_migration(
                    applied, failed, True, f"idx_mpr_tl_fecha_turno_art_op en {tbl_tl}"
                )
            if not indice_existe(cursor, tbl_tl, "idx_mpr_tl_fecha_art_dest"):
                cursor.execute(
                    "CREATE INDEX `idx_mpr_tl_fecha_art_dest` ON `{}` "
                    "(fecha_produccion, id_articulo, tipo_destino)".format(ttl)
                )
                _append_migration(
                    applied, failed, True, f"idx_mpr_tl_fecha_art_dest en {tbl_tl}"
                )

        tbl_cc_borr = nombre_tabla_real(cursor, "mpr_clasificacion_borrador")
        if not tbl_cc_borr:
            sql_borrador = app_path / "sql" / "006_mpr_clasificacion_borrador.sql"
            if sql_borrador.is_file():
                for stmt in _split_sql_statements(sql_borrador.read_text(encoding="utf-8")):
                    stmt = _sc_sql_strip_leading_comments(stmt)
                    if stmt:
                        cursor.execute(stmt)
                _append_migration(
                    applied,
                    failed,
                    True,
                    "DDL MPR borrador CC (006_mpr_clasificacion_borrador.sql)",
                )

        tbl_cc_borr_cons = nombre_tabla_real(cursor, "mpr_cc_borrador")
        if not tbl_cc_borr_cons:
            sql_borrador_cons = app_path / "sql" / "007_mpr_cc_borrador_consolidado.sql"
            if sql_borrador_cons.is_file():
                for stmt in _split_sql_statements(
                    sql_borrador_cons.read_text(encoding="utf-8")
                ):
                    stmt = _sc_sql_strip_leading_comments(stmt)
                    if stmt:
                        cursor.execute(stmt)
                _append_migration(
                    applied,
                    failed,
                    True,
                    "DDL MPR borrador CC consolidado (007_mpr_cc_borrador_consolidado.sql)",
                )

        # Atribución inmutable de producción y CC. No completar históricos por inferencia.
        for tabla, campos in (
            ("mpr_parte_linea", (("id_mpr_linea", "BIGINT NULL"),)),
            ("mpr_parte_ajuste", (("id_mpr_linea", "BIGINT NULL"),)),
            ("mpr_transicion_lote", (
                ("id_mpr_linea", "BIGINT NULL"),
                ("id_solicitud_cc", "CHAR(36) NULL"),
            )),
            ("mpr_cc_borrador_linea", (("id_mpr_linea", "BIGINT NOT NULL DEFAULT 0"),)),
        ):
            real = nombre_tabla_real(cursor, tabla)
            if not real:
                continue
            segura = real.replace("`", "``")
            for campo, ddl in campos:
                if not columna_existe(cursor, real, campo):
                    cursor.execute(f"ALTER TABLE `{segura}` ADD COLUMN {campo} {ddl}")
                    _append_migration(applied, failed, True, f"{real}.{campo}")
            if tabla == "mpr_transicion_lote" and not indice_existe(cursor, real, "idx_mpr_tl_solicitud_cc_art"):
                cursor.execute(
                    f"CREATE INDEX idx_mpr_tl_solicitud_cc_art ON `{segura}` (id_solicitud_cc, id_articulo)"
                )
            if tabla == "mpr_cc_borrador_linea":
                anterior = "uk_mpr_cc_borrador_cons_linea"
                nueva = "uk_mpr_cc_borrador_cons_art_op_turno_linea"
                tiene_vieja = indice_existe(cursor, real, anterior)
                tiene_nueva = indice_existe(cursor, real, nueva)
                cambios = [f"DROP INDEX {anterior}"] if tiene_vieja else []
                if not tiene_nueva:
                    cambios.append(
                        f"ADD UNIQUE INDEX {nueva} "
                        "(id_mpr_cc_borrador, id_articulo, id_operario, id_mpr_turno, id_mpr_linea)"
                    )
                if cambios:
                    cursor.execute(f"ALTER TABLE `{segura}` " + ", ".join(cambios))

        # Armado: fecha_realizado / estado / ítems de borrador (007)
        tbl_al = nombre_tabla_real(cursor, "mpr_armado_lote")
        if tbl_al:
            tal = tbl_al.replace("`", "``")
            for col, ddl in (
                (
                    "fecha_realizado",
                    "DATE NULL COMMENT 'Fecha de realizado del armado (puede ser pasada)'",
                ),
                (
                    "estado",
                    "VARCHAR(20) NOT NULL DEFAULT 'aprobado' "
                    "COMMENT 'borrador | aprobado | anulado'",
                ),
                (
                    "movimiento_fisico_ok",
                    "TINYINT(1) NOT NULL DEFAULT 1 "
                    "COMMENT '1 si ya hay MSTOCK del lote'",
                ),
                (
                    "detalle",
                    "VARCHAR(500) NOT NULL DEFAULT '' "
                    "COMMENT 'Detalle cabecera del lote'",
                ),
            ):
                if not columna_existe(cursor, tbl_al, col):
                    cursor.execute(
                        "ALTER TABLE `{}` ADD COLUMN {} {}".format(tal, col, ddl)
                    )
                    _append_migration(applied, failed, True, f"{tbl_al}.{col}")
            if not indice_existe(cursor, tbl_al, "idx_mpr_armado_lote_estado_fecha"):
                cursor.execute(
                    "CREATE INDEX `idx_mpr_armado_lote_estado_fecha` ON `{}` "
                    "(estado, fecha_realizado)".format(tal)
                )
                _append_migration(
                    applied, failed, True, f"idx_mpr_armado_lote_estado_fecha en {tbl_al}"
                )

        tbl_ali = nombre_tabla_real(cursor, "mpr_armado_lote_item")
        if not tbl_ali:
            sql_armado_fecha = app_path / "sql" / "007_mpr_armado_lote_fecha_estado.sql"
            if sql_armado_fecha.is_file():
                # Solo CREATE TABLE (los ALTER ya se aplicaron arriba de forma idempotente)
                for stmt in _split_sql_statements(
                    sql_armado_fecha.read_text(encoding="utf-8")
                ):
                    stmt = _sc_sql_strip_leading_comments(stmt)
                    if not stmt:
                        continue
                    upper = stmt.lstrip().upper()
                    if upper.startswith("CREATE TABLE"):
                        cursor.execute(stmt)
                _append_migration(
                    applied,
                    failed,
                    True,
                    "DDL MPR armado ítems lote (007 CREATE TABLE)",
                )

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_mpr_core_tables_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


#: Estados de ``mpr_parte`` cuyos renglones completa el backfill legacy de cantidades.
MPR_BACKFILL_CANTIDADES_ESTADOS: Tuple[str, ...] = ("aprobado",)


def backfill_cantidades_parte_linea(cursor, tbl_pl: str, tbl_p: str) -> int:
    """
    Backfill legacy ÚNICO y acotado de ``cantidad_declarada`` / ``cantidad_aprobada``.

    Solo completa renglones de partes APROBADOS cuya ``cantidad_declarada`` sigue en el
    DEFAULT 0 y ``cantidad_aprobada`` en NULL (todavía sin backfill). Los partes móviles o de
    planilla en borrador/pendiente guardan ``cantidad = 0`` y la cifra real solo en
    ``cantidad_declarada``: el UPDATE anterior (sin filtro de estado) la pisaba con 0.

    Es una función aparte para que ``manage.py mpr_migrar_multilinea`` pueda verificar su
    comportamiento real (contra tablas TEMPORARY) antes de tocar producción.
    Devuelve la cantidad de renglones modificados.
    """
    tpl = tbl_pl.replace("`", "``")
    tp = tbl_p.replace("`", "``")
    estados = ", ".join(["%s"] * len(MPR_BACKFILL_CANTIDADES_ESTADOS))
    cursor.execute(
        "UPDATE `{pl}` pl INNER JOIN `{p}` p ON p.id_mpr_parte = pl.id_mpr_parte "
        "SET pl.cantidad_declarada = pl.cantidad, pl.cantidad_aprobada = pl.cantidad "
        "WHERE pl.cantidad_aprobada IS NULL "
        "AND p.estado IN ({estados}) "
        "AND pl.cantidad_declarada = 0".format(pl=tpl, p=tp, estados=estados),
        MPR_BACKFILL_CANTIDADES_ESTADOS,
    )
    return int(cursor.rowcount or 0)


def run_mpr_maquina_linea_mysql(conn) -> Dict[str, Any]:
    """
    Trazabilidad MPR por máquina/línea/operario.

    - Crea tablas nuevas (``003_mpr_maquina_linea_tables.sql``): mpr_linea, mpr_maquina,
      mpr_maquina_linea, mpr_maquina_articulo, mpr_operario_linea, mpr_operario_usuario.
    - Extiende el ledger de partes (estado/origen/gap/máquina) y el roster (override de línea)
      de forma idempotente (equivalente a ``004_mpr_parte_maquina_gap.sql``).

    Idempotente. Ver openspec/changes/mpr-trazabilidad-maquina-linea-operario/design.md.
    """
    from django.apps import apps

    applied: List[str] = []
    failed: List[str] = []
    backfill_rows = 0
    try:
        app_path = Path(apps.get_app_config("mpr").path)
    except LookupError:
        msg = "La app Django «mpr» no está instalada."
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    sql_path = app_path / "sql" / "003_mpr_maquina_linea_tables.sql"
    if not sql_path.is_file():
        msg = f"No se encontró el archivo {sql_path}"
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    cursor = conn.cursor()
    try:
        # 1) Tablas nuevas (CREATE TABLE IF NOT EXISTS — idempotente)
        sql_content = sql_path.read_text(encoding="utf-8")
        raw_statements = _split_sql_statements(sql_content)
        for stmt in raw_statements:
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                cursor.execute(stmt)
        _append_migration(
            applied, failed, True, "DDL MPR máquina/línea (003_mpr_maquina_linea_tables.sql)"
        )

        # 1b) mpr_maquina — observación persistente planilla Control de Calidad
        tbl_m = nombre_tabla_real(cursor, "mpr_maquina")
        if tbl_m:
            tm = tbl_m.replace("`", "``")
            if not columna_existe(cursor, tbl_m, "observacion_planilla"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN observacion_planilla VARCHAR(220) NULL "
                    "COMMENT 'Observación persistente planilla Control de Calidad'".format(tm)
                )
                _append_migration(applied, failed, True, f"{tbl_m}.observacion_planilla")

        # 2) mpr_parte — estado/origen/auditoría de aprobación
        tbl_p = nombre_tabla_real(cursor, "mpr_parte")
        if tbl_p:
            tp = tbl_p.replace("`", "``")
            for col, ddl in (
                (
                    "estado",
                    "VARCHAR(12) NOT NULL DEFAULT 'aprobado' "
                    "COMMENT 'borrador | pendiente | aprobado'",
                ),
                (
                    "origen",
                    "VARCHAR(20) NOT NULL DEFAULT 'directo_supervisor' "
                    "COMMENT 'movil_operario | directo_supervisor'",
                ),
                ("id_usuario_supervisor", "INT NULL COMMENT 'Supervisor que aprobó'"),
                ("aprobado_en", "DATETIME NULL COMMENT 'Timestamp de aprobación'"),
            ):
                if not columna_existe(cursor, tbl_p, col):
                    cursor.execute("ALTER TABLE `{}` ADD COLUMN {} {}".format(tp, col, ddl))
                    _append_migration(applied, failed, True, f"{tbl_p}.{col}")
            if not indice_existe(cursor, tbl_p, "idx_mpr_parte_estado"):
                cursor.execute("CREATE INDEX `idx_mpr_parte_estado` ON `{}`(estado)".format(tp))
                _append_migration(applied, failed, True, f"idx_mpr_parte_estado en {tbl_p}")

        # 3) mpr_parte_linea — máquina + gap declarado/aprobado
        tbl_pl = nombre_tabla_real(cursor, "mpr_parte_linea")
        if tbl_pl:
            tpl = tbl_pl.replace("`", "``")
            for col, ddl in (
                (
                    "id_mpr_maquina",
                    "BIGINT NULL COMMENT 'FK lógica mpr_maquina.id_mpr_maquina'",
                ),
                (
                    "maquina_nombre",
                    "VARCHAR(100) NULL COMMENT 'Snapshot código/nombre máquina'",
                ),
                (
                    "cantidad_declarada",
                    "DECIMAL(15,2) NOT NULL DEFAULT 0 COMMENT 'Declarada por operario (pares)'",
                ),
                (
                    "cantidad_aprobada",
                    "DECIMAL(15,2) NULL COMMENT 'Aprobada por supervisor (pares)'",
                ),
                (
                    "gap",
                    "DECIMAL(15,2) NOT NULL DEFAULT 0 COMMENT 'aprobada - declarada'",
                ),
                ("motivo", "VARCHAR(255) NULL COMMENT 'Requerido si gap != 0'"),
            ):
                if not columna_existe(cursor, tbl_pl, col):
                    cursor.execute("ALTER TABLE `{}` ADD COLUMN {} {}".format(tpl, col, ddl))
                    _append_migration(applied, failed, True, f"{tbl_pl}.{col}")
            # Backfill legacy ÚNICO y acotado (ver backfill_cantidades_parte_linea).
            n_bf = backfill_cantidades_parte_linea(cursor, tbl_pl, tbl_p or "mpr_parte")
            backfill_rows += n_bf
            if n_bf:
                _append_migration(
                    applied,
                    failed,
                    True,
                    f"{tbl_pl}: backfill declarada/aprobada en {n_bf} línea(s)",
                )
            # Unicidad incluye máquina (una fila por parte×artículo×operario×máquina)
            if indice_existe(cursor, tbl_pl, "uk_mpr_parte_linea") and not indice_existe(
                cursor, tbl_pl, "uk_mpr_parte_linea_maq"
            ):
                # La FK a mpr_parte usa uk_mpr_parte_linea como índice; crear uno de respaldo
                # sobre id_mpr_parte antes de poder eliminar la unique key.
                if not indice_existe(cursor, tbl_pl, "idx_mpr_pl_parte"):
                    cursor.execute(
                        "CREATE INDEX `idx_mpr_pl_parte` ON `{}`(id_mpr_parte)".format(tpl)
                    )
                cursor.execute("ALTER TABLE `{}` DROP INDEX uk_mpr_parte_linea".format(tpl))
                cursor.execute(
                    "ALTER TABLE `{}` ADD UNIQUE KEY uk_mpr_parte_linea_maq "
                    "(id_mpr_parte, id_articulo, id_operario, id_mpr_maquina)".format(tpl)
                )
                _append_migration(applied, failed, True, f"{tbl_pl}: unicidad incluye máquina")

        # 4) mpr_roster_dia — override de línea
        tbl_r = nombre_tabla_real(cursor, "mpr_roster_dia")
        if tbl_r:
            tr = tbl_r.replace("`", "``")
            if not columna_existe(cursor, tbl_r, "id_mpr_linea"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN id_mpr_linea BIGINT NULL "
                    "COMMENT 'Override de línea; NULL = habitual'".format(tr)
                )
                _append_migration(applied, failed, True, f"{tbl_r}.id_mpr_linea")

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_mpr_maquina_linea_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
        # Renglones tocados por backfill_cantidades_parte_linea (puede quedar comiteado por DDL posterior).
        "backfill_rows": backfill_rows,
    }


def run_mpr_roster_multi_turno_mysql(conn) -> Dict[str, Any]:
    """
    Amplía la UK de ``mpr_roster_dia`` a multi-turno:
    ``(fecha, id_operario, id_mpr_turno)`` reemplaza ``(fecha, id_operario)``.

    Idempotente. **No** ejecuta DELETE/TRUNCATE/UPDATE masivo de filas de roster.
    Ver ``docs/mpr/DISENO_ROSTER_OVERRIDE_LINEA_Y_MULTI_TURNO.md`` §5.2 y
    ``mpr/sql/005_mpr_roster_multi_turno_uk.sql``.
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        tbl_r = nombre_tabla_real(cursor, "mpr_roster_dia")
        if not tbl_r:
            _append_migration(
                applied,
                failed,
                True,
                "mpr_roster_dia: tabla ausente (skip)",
            )
            conn.commit()
            return {
                "success": True,
                "message": mensaje_final(applied, failed),
                "migrations_applied": applied,
                "migrations_failed": failed,
            }

        tr = tbl_r.replace("`", "``")
        uk_nueva = "uk_mpr_roster_fecha_operario_turno"
        uk_vieja = "uk_mpr_roster_fecha_operario"

        if indice_existe(cursor, tbl_r, uk_nueva):
            _append_migration(
                applied,
                failed,
                True,
                f"{tbl_r}: UK multi-turno ya presente (no-op)",
            )
        elif indice_existe(cursor, tbl_r, uk_vieja):
            cursor.execute(
                "ALTER TABLE `{}` DROP INDEX `{}`".format(tr, uk_vieja)
            )
            cursor.execute(
                "ALTER TABLE `{}` ADD UNIQUE KEY `{}` "
                "(fecha, id_operario, id_mpr_turno)".format(tr, uk_nueva)
            )
            _append_migration(
                applied,
                failed,
                True,
                f"{tbl_r}: UK migrada de (fecha, operario) a multi-turno",
            )
        else:
            cursor.execute(
                "ALTER TABLE `{}` ADD UNIQUE KEY `{}` "
                "(fecha, id_operario, id_mpr_turno)".format(tr, uk_nueva)
            )
            _append_migration(
                applied,
                failed,
                True,
                f"{tbl_r}: UK multi-turno creada",
            )

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_mpr_roster_multi_turno_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }



def run_mpr_roster_lineas_apoyo_mysql(conn) -> Dict[str, Any]:
    """Agrega el detalle de líneas de apoyo; no reescribe el roster."""
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        prerequisites = ("mpr_roster_dia", "mpr_linea", "mpr_parte_linea")
        missing = [table for table in prerequisites if not nombre_tabla_real(cursor, table)]
        if missing:
            raise ValueError("Faltan las tablas MPR: " + ", ".join(missing))
        if not columna_existe(cursor, "mpr_parte_linea", "id_mpr_linea"):
            raise ValueError("Aplicá primero MPR — tablas core (atribución de línea en el parte).")
        sql_path = Path(__file__).resolve().parents[3] / "mpr" / "sql" / "008_mpr_roster_linea_apoyo.sql"
        for stmt in _split_sql_statements(sql_path.read_text(encoding="utf-8")):
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                cursor.execute(stmt)
        conn.commit()
        applied.append("mpr_roster_linea_apoyo")
    except Exception as e:
        conn.rollback()
        logger.exception("run_mpr_roster_lineas_apoyo_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()
    return {
        "success": not failed,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_self_checkout_core_tables_mysql(conn) -> Dict[str, Any]:
    """
    Crea las tablas ``self_checkout_*`` (kiosco, carrito, sesión, etc.) si no existen
    y añade columnas que usa la UI (``enviar_factura_email``, ``modo_tpv``, columnas TPV en ítems).

    Equivalente a ``manage.py create_self_checkout_tables`` más alters idempotentes de las migraciones 003 y 005.
    """
    applied: List[str] = []
    failed: List[str] = []
    from django.apps import apps

    try:
        app_path = Path(apps.get_app_config("self_checkout").path)
    except LookupError:
        msg = "La app Django «self_checkout» no está instalada."
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    sql_path = app_path / "sql" / "001_self_checkout_tables.sql"
    if not sql_path.is_file():
        msg = f"No se encontró el archivo {sql_path}"
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    cursor = conn.cursor()
    try:
        sql_content = sql_path.read_text(encoding="utf-8")
        raw_statements = _split_sql_statements(sql_content)
        statements: List[str] = []
        for stmt in raw_statements:
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                statements.append(stmt)

        for stmt in statements:
            cursor.execute(stmt)
        _append_migration(applied, failed, True, "DDL self_checkout (001_self_checkout_tables.sql)")

        tk = nombre_tabla_real(cursor, "self_checkout_kiosk")
        if tk:
            tq = tk.replace("`", "``")
            if not columna_existe(cursor, tk, "enviar_factura_email"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN enviar_factura_email TINYINT(1) NOT NULL DEFAULT 1 "
                    "COMMENT '1=habilitar solicitud y envío de factura por email'".format(tq)
                )
                _append_migration(applied, failed, True, f"{tk}.enviar_factura_email")
            if not columna_existe(cursor, tk, "modo_tpv"):
                cursor.execute(
                    "ALTER TABLE `{}` ADD COLUMN modo_tpv TINYINT(1) NOT NULL DEFAULT 0 COMMENT '1=TPV'".format(
                        tq
                    )
                )
                _append_migration(applied, failed, True, f"{tk}.modo_tpv")

        tci = nombre_tabla_real(cursor, "self_checkout_cart_item")
        if tci:
            tcq = tci.replace("`", "``")
            for col, ddl in (
                ("codigo_barras", "VARCHAR(64) DEFAULT NULL COMMENT 'Código de barra'"),
                ("porcentaje_descuento", "DECIMAL(8,4) NOT NULL DEFAULT 0 COMMENT '% descuento renglón'"),
                ("promocion", "VARCHAR(255) DEFAULT NULL COMMENT 'Promoción'"),
                ("detalle", "TEXT DEFAULT NULL COMMENT 'Detalle renglón'"),
            ):
                if not columna_existe(cursor, tci, col):
                    cursor.execute("ALTER TABLE `{}` ADD COLUMN {} {}".format(tcq, col, ddl))
                    _append_migration(applied, failed, True, f"{tci}.{col}")

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_self_checkout_core_tables_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_synap_permisos_tables_mysql(conn) -> Dict[str, Any]:
    """
    Crea las tablas ``synap_*`` (permisos y roles Synap independientes de
    AdministraNET) si no existen y siembra el catálogo ``synap_permiso``.

    NO escribe en ``permiso_sistema``/``permiso_sistema_puesto`` (tablas VB6).
    Equivalente a ``manage.py apply_synap_permisos_tables``. Idempotente.
    """
    from django.apps import apps

    applied: List[str] = []
    failed: List[str] = []
    try:
        app_path = Path(apps.get_app_config("core").path)
    except LookupError:
        msg = "La app Django «core» no está instalada."
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    sql_path = app_path / "sql" / "001_synap_permisos_tables.sql"
    if not sql_path.is_file():
        msg = f"No se encontró el archivo {sql_path}"
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    cursor = conn.cursor()
    try:
        sql_content = sql_path.read_text(encoding="utf-8")
        raw_statements = _split_sql_statements(sql_content)
        statements: List[str] = []
        for stmt in raw_statements:
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                statements.append(stmt)

        for stmt in statements:
            cursor.execute(stmt)
        _append_migration(applied, failed, True, "DDL Synap permisos (001_synap_permisos_tables.sql)")
        cursor.close()

        # Seed idempotente del catálogo (import diferido para evitar ciclo).
        from core.services.synap_permisos_seed import seed_synap_permiso_catalog

        seed_res = seed_synap_permiso_catalog(conn)
        _append_migration(
            applied, failed, bool(seed_res.get("success")), seed_res.get("message", "Seed synap_permiso")
        )

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_synap_permisos_tables_mysql: %s", e)
        failed.append(str(e))
        try:
            cursor.close()
        except Exception:
            pass

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_permisos_sistema_mod_precio_pedido_mysql(conn) -> Dict[str, Any]:
    """Añade ``permisos_sistema.mod_precio_pedido`` (Si/No) por puesto."""
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        tbl = nombre_tabla_real(cursor, "permisos_sistema")
        if not tbl:
            cursor.close()
            return {
                "success": True,
                "message": "Tabla permisos_sistema no existe; omitido.",
                "migrations_applied": [],
                "migrations_failed": [],
            }
        if not columna_existe(cursor, tbl, "mod_precio_pedido"):
            cursor.execute(
                "ALTER TABLE `{}` ADD COLUMN mod_precio_pedido VARCHAR(2) NOT NULL "
                "DEFAULT 'No' COMMENT 'Modificar precio de línea en pedido Synap'".format(
                    tbl.replace("`", "``")
                )
            )
            _append_migration(applied, failed, True, "permisos_sistema.mod_precio_pedido")
        else:
            _append_migration(
                applied, failed, True, "permisos_sistema.mod_precio_pedido (ya existía)"
            )
        conn.commit()
        cursor.close()
    except Exception as e:
        conn.rollback()
        logger.exception("run_permisos_sistema_mod_precio_pedido_mysql: %s", e)
        failed.append(str(e))
        try:
            cursor.close()
        except Exception:
            pass
    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_mpr_lista_produccion_detalle_corregir_pk_nombre_mysql(conn) -> Dict[str, Any]:
    """
    Renombra la PK de ``lista_produccion_detalle`` a ``id_lista_detalle`` cuando el nombre
    físico quedó corrupto (p. ej. ``id\\x1f_lista_detalle``) tras una migración parcial.
    Sin este arreglo, Synap puede confundir ``id_lista_produccion`` (FK) con la PK de fila
    y la sincronización de demanda por reserva pisa las líneas de pedidos PED.
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        tbl_detalle = nombre_tabla_real(cursor, "lista_produccion_detalle")
        if not tbl_detalle:
            cursor.close()
            return {
                "success": True,
                "message": "Tabla lista_produccion_detalle no existe; omitido.",
                "migrations_applied": [],
                "migrations_failed": [],
            }

        if columna_existe(cursor, tbl_detalle, "id_lista_detalle"):
            cursor.close()
            return {
                "success": True,
                "message": "Columna id_lista_detalle ya existe; no se requiere corrección.",
                "migrations_applied": [],
                "migrations_failed": [],
            }

        pk_fisica = columna_primary_key(cursor, tbl_detalle)
        if not pk_fisica or not es_nombre_logico_id_lista_detalle(pk_fisica):
            cursor.close()
            return {
                "success": True,
                "message": "No se detectó PK corrupta de id_lista_detalle; omitido.",
                "migrations_applied": [],
                "migrations_failed": [],
            }

        tbl_esc = tbl_detalle.replace("`", "``")
        pk_esc = pk_fisica.replace("`", "``")
        conn.autocommit(False)
        try:
            cursor.execute(
                "ALTER TABLE `{}` CHANGE COLUMN `{}` id_lista_detalle BIGINT NOT NULL AUTO_INCREMENT".format(
                    tbl_esc, pk_esc
                )
            )
            applied.append(
                "Renombrar PK lista_produccion_detalle ({!r} → id_lista_detalle)".format(pk_fisica)
            )
            conn.commit()
        except Exception as inner:
            conn.rollback()
            raise inner
    except Exception as e:
        logger.exception("run_mpr_lista_produccion_detalle_corregir_pk_nombre_mysql: %s", e)
        failed.append(str(e))
    finally:
        conn.autocommit(True)
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# Asignación vendedor ↔ cliente / marca (Synap ventas + ecom)
# ---------------------------------------------------------------------------

_ECOM_FUENTE_VENDEDOR_CONFIG: Tuple[Dict[str, str], ...] = (
    {
        "key_permiso": "ecom_fuente_vendedor_cliente",
        "nombre_permiso": "Fuente relación vendedor-cliente",
        "detalle_permiso": (
            "legacy: filtra por cliente.CodViajante; "
            "tabla: filtra por vendedores_clientes_asignacion"
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Texto",
        "valor_permiso": "legacy",
        "detalle_valor_permiso": "legacy-tabla",
    },
    {
        "key_permiso": "ecom_fuente_vendedor_marca",
        "nombre_permiso": "Fuente relación vendedor-marca",
        "detalle_permiso": (
            "legacy: sin tabla de asignación por marca; "
            "tabla: usa vendedores_marcas_asignacion"
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Texto",
        "valor_permiso": "legacy",
        "detalle_valor_permiso": "legacy-tabla",
    },
)


_ECOM_AJUSTES_VENTAS_CONFIG: Tuple[Dict[str, str], ...] = (
    {
        "key_permiso": "ecom_validar_stock_pedidos",
        "nombre_permiso": "Validar stock en pedidos",
        "detalle_permiso": (
            "Si: bloquea PED sin stock disponible. "
            "No: permite confirmar pedidos aunque falte stock (faltante fabricable vía MPR)."
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Si/No",
        "valor_permiso": "Si",
        "detalle_valor_permiso": "Si-No",
    },
    {
        "key_permiso": "ecom_enviar_mail_confirmar_pedido",
        "nombre_permiso": "Enviar mail al confirmar pedido",
        "detalle_permiso": (
            "Si: encola mail de confirmación al cliente al confirmar un pedido (PED). "
            "No: no envía mail automático (el usuario puede encolar manualmente)."
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Si/No",
        "valor_permiso": "Si",
        "detalle_valor_permiso": "Si-No",
    },
    {
        "key_permiso": "ecom_workflow_jerarquia_comercial",
        "nombre_permiso": "Workflow jerarquía comercial",
        "detalle_permiso": (
            "Si: alcance comercial vía organigrama G->S->V. "
            "No: carteras JSON legacy (paridad actual)."
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Si/No",
        "valor_permiso": "No",
        "detalle_valor_permiso": "Si-No",
    },
    {
        "key_permiso": "ecom_aprobacion_pedidos_activa",
        "nombre_permiso": "Aprobación comercial de pedidos",
        "detalle_permiso": (
            "Si: activa cola de aprobación comercial (requiere workflow jerarquía)."
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Si/No",
        "valor_permiso": "No",
        "detalle_valor_permiso": "Si-No",
    },
    {
        "key_permiso": "ecom_aprobacion_umbral_monto",
        "nombre_permiso": "Umbral monto aprobación pedidos",
        "detalle_permiso": "Monto total que dispara aprobación. Vacío = regla inactiva.",
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Numero",
        "valor_permiso": "",
        "detalle_valor_permiso": "",
    },
    {
        "key_permiso": "ecom_aprobacion_umbral_desc_pie",
        "nombre_permiso": "Umbral descuento pie aprobación",
        "detalle_permiso": "Descuento pie (%) que dispara aprobación. Vacío = inactiva.",
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Numero",
        "valor_permiso": "",
        "detalle_valor_permiso": "",
    },
    {
        "key_permiso": "ecom_aprobacion_umbral_desc_renglon",
        "nombre_permiso": "Umbral descuento renglón aprobación",
        "detalle_permiso": "Descuento renglón (%) que dispara aprobación. Vacío = inactiva.",
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Numero",
        "valor_permiso": "",
        "detalle_valor_permiso": "",
    },
    {
        "key_permiso": "ecom_objetivos_en_pedidos",
        "nombre_permiso": "Atajo objetivos en hub pedidos",
        "detalle_permiso": "Si: muestra atajo a objetivos de venta desde el hub de pedidos.",
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Si/No",
        "valor_permiso": "No",
        "detalle_valor_permiso": "Si-No",
    },
    {
        "key_permiso": "ecom_backorder_en_pedidos",
        "nombre_permiso": "Atajo backorder en hub pedidos",
        "detalle_permiso": "Si: habilita atajo backorder desde el hub de pedidos.",
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Si/No",
        "valor_permiso": "No",
        "detalle_valor_permiso": "Si-No",
    },
)


_ECOM_CREDITO_PEDIDOS_CONFIG: Tuple[Dict[str, str], ...] = (
    {
        "key_permiso": "ecom_credito_pedidos_activa",
        "nombre_permiso": "Workflow crédito en pedidos",
        "detalle_permiso": (
            "Si: evaluación unificada $+días+exposición, cola Finanzas y hold prep. "
            "No: legacy solo mora en días."
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Si/No",
        "valor_permiso": "No",
        "detalle_valor_permiso": "Si-No",
    },
    {
        "key_permiso": "ecom_credito_hold_prep_activo",
        "nombre_permiso": "Hold preparación por crédito",
        "detalle_permiso": (
            "Si: bloquea preparación cuando el PED queda No Autorizado por crédito "
            "(requiere workflow crédito activo)."
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Si/No",
        "valor_permiso": "No",
        "detalle_valor_permiso": "Si-No",
    },
    {
        "key_permiso": "ecom_credito_aviso_sla_horas",
        "nombre_permiso": "SLA anti-ruido avisos crédito (horas)",
        "detalle_permiso": (
            "Ventana de deduplicación de mails de cobranza por cliente/tipo/canal. "
            "Default 24 h."
        ),
        "grupo_permiso": "Ecom Ventas",
        "tipo_permiso": "Numero",
        "valor_permiso": "24",
        "detalle_valor_permiso": "",
    },
)


def _tabla_existe(cursor, table_name: str) -> bool:
    cursor.execute(
        """
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema = DATABASE() AND table_name = %s
        """,
        (table_name,),
    )
    row = cursor.fetchone()
    return bool(row and int(row[0] or 0) > 0)


def _ecom_config_key_existe(cursor, tabla: str, key_permiso: str) -> bool:
    if not _tabla_existe(cursor, tabla):
        return False
    tbl = nombre_tabla_real(cursor, tabla) or tabla
    cursor.execute(
        f"SELECT 1 FROM `{tbl.replace('`', '``')}` WHERE key_permiso = %s LIMIT 1",
        (key_permiso,),
    )
    return cursor.fetchone() is not None


def _insertar_ecom_config_si_falta(
    cursor,
    tabla: str,
    row: Dict[str, str],
    applied: List[str],
    failed: List[str],
) -> None:
    key = row["key_permiso"]
    if _ecom_config_key_existe(cursor, tabla, key):
        _append_migration(applied, failed, True, f"{tabla}.{key} ya existe (omitido)")
        return
    tbl = nombre_tabla_real(cursor, tabla) or tabla
    tbl_esc = tbl.replace("`", "``")
    cursor.execute(
        f"""
        INSERT INTO `{tbl_esc}` (
            key_permiso, nombre_permiso, detalle_permiso,
            grupo_permiso, tipo_permiso, valor_permiso, detalle_valor_permiso
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            row["key_permiso"],
            row["nombre_permiso"],
            row["detalle_permiso"],
            row["grupo_permiso"],
            row["tipo_permiso"],
            row["valor_permiso"],
            row["detalle_valor_permiso"],
        ),
    )
    _append_migration(applied, failed, True, f"INSERT {tabla}.{key}")


def _columna_existe(cursor, table_name: str, column_name: str) -> bool:
    return columna_existe(cursor, table_name, column_name)


def _indice_existe(cursor, table_name: str, index_name: str) -> bool:
    return indice_existe(cursor, table_name, index_name)


def _aplicar_ddl_ecom_vcm_sucursal(cursor, applied: List[str], failed: List[str]) -> None:
    """DDL 002: columna id_cliente_domicilio, unique cuaterna e índice (idempotente)."""
    if not _tabla_existe(cursor, "ecom_vendedor_cliente_marca"):
        _append_migration(applied, failed, True, "ecom_vendedor_cliente_marca ausente (omitido 002)")
        return
    tbl = nombre_tabla_real(cursor, "ecom_vendedor_cliente_marca") or "ecom_vendedor_cliente_marca"
    tbl_esc = tbl.replace("`", "``")
    try:
        if not _columna_existe(cursor, tbl, "id_cliente_domicilio"):
            cursor.execute(
                f"""
                ALTER TABLE `{tbl_esc}`
                ADD COLUMN id_cliente_domicilio INT NOT NULL DEFAULT 0
                    COMMENT 'cliente_domicilio.id_cliente_domicilio — 0 = sin sucursal'
                    AFTER id_cliente
                """
            )
            _append_migration(applied, failed, True, "ADD COLUMN id_cliente_domicilio (ecom_vendedor_cliente_marca)")
        else:
            _append_migration(applied, failed, True, "id_cliente_domicilio ya existe (omitido)")

        if _indice_existe(cursor, tbl, "uk_evcm_cliente_marca_activo"):
            cursor.execute(f"ALTER TABLE `{tbl_esc}` DROP INDEX uk_evcm_cliente_marca_activo")
            _append_migration(applied, failed, True, "DROP INDEX uk_evcm_cliente_marca_activo")

        if not _indice_existe(cursor, tbl, "uk_evcm_cliente_sucursal_marca_activo"):
            cursor.execute(
                f"""
                ALTER TABLE `{tbl_esc}`
                ADD UNIQUE KEY uk_evcm_cliente_sucursal_marca_activo (
                    id_cliente, id_cliente_domicilio, CodMarca, anulado_activo
                )
                """
            )
            _append_migration(applied, failed, True, "ADD UNIQUE uk_evcm_cliente_sucursal_marca_activo")
        else:
            _append_migration(applied, failed, True, "uk_evcm_cliente_sucursal_marca_activo ya existe (omitido)")

        if not _indice_existe(cursor, tbl, "idx_evcm_domicilio"):
            cursor.execute(f"ALTER TABLE `{tbl_esc}` ADD KEY idx_evcm_domicilio (id_cliente_domicilio)")
            _append_migration(applied, failed, True, "ADD INDEX idx_evcm_domicilio")
        else:
            _append_migration(applied, failed, True, "idx_evcm_domicilio ya existe (omitido)")
    except Exception as e:
        logger.exception("_aplicar_ddl_ecom_vcm_sucursal: %s", e)
        _append_migration(applied, failed, False, "DDL 002 ecom_vendedor_cliente_marca_sucursal", str(e))


def _migrar_ternas_vcm_a_cuaternas(cursor, applied: List[str], failed: List[str]) -> None:
    """
    Expande filas activas sin sucursal (id_cliente_domicilio=0) a una fila por domicilio activo.
    Si el cliente no tiene domicilios, conserva id_cliente_domicilio=0 (edge case documentado).
    """
    if not _tabla_existe(cursor, "ecom_vendedor_cliente_marca"):
        return
    if not _columna_existe(cursor, "ecom_vendedor_cliente_marca", "id_cliente_domicilio"):
        return
    tbl = nombre_tabla_real(cursor, "ecom_vendedor_cliente_marca") or "ecom_vendedor_cliente_marca"
    tbl_esc = tbl.replace("`", "``")
    try:
        cursor.execute(
            f"""
            SELECT id, CodViajante, id_cliente, CodMarca, COALESCE(usuario_mod, '-')
            FROM `{tbl_esc}`
            WHERE COALESCE(anulado, 'No') = 'No'
              AND COALESCE(id_cliente_domicilio, 0) = 0
            """
        )
        filas = cursor.fetchall() or []
        expandidas = 0
        anuladas = 0
        sin_domicilio = 0
        for row in filas:
            id_terna, cv, idc, cm, um = row[0], row[1], row[2], row[3], row[4]
            cursor.execute(
                """
                SELECT id_cliente_domicilio
                FROM cliente_domicilio
                WHERE id_cliente = %s
                  AND COALESCE(anulado, 'No') = 'No'
                ORDER BY id_cliente_domicilio ASC
                """,
                [idc],
            )
            domicilios = [int(r[0]) for r in (cursor.fetchall() or []) if r and r[0] is not None]
            if not domicilios:
                sin_domicilio += 1
                continue
            usuario = (um or "-")[:60]
            for id_dom in domicilios:
                cursor.execute(
                    f"""
                    SELECT 1 FROM `{tbl_esc}`
                    WHERE CodViajante = %s
                      AND id_cliente = %s
                      AND CodMarca = %s
                      AND id_cliente_domicilio = %s
                      AND COALESCE(anulado, 'No') = 'No'
                    LIMIT 1
                    """,
                    [cv, idc, cm, id_dom],
                )
                if cursor.fetchone():
                    continue
                cursor.execute(
                    f"""
                    INSERT INTO `{tbl_esc}`
                        (CodViajante, id_cliente, id_cliente_domicilio, CodMarca, anulado, usuario_mod)
                    VALUES (%s, %s, %s, %s, 'No', %s)
                    """,
                    [cv, idc, id_dom, cm, usuario],
                )
                expandidas += 1
            cursor.execute(
                f"""
                UPDATE `{tbl_esc}`
                SET anulado = 'Si', usuario_mod = %s
                WHERE id = %s AND COALESCE(anulado, 'No') = 'No'
                """,
                [usuario, id_terna],
            )
            anuladas += 1
        msg = (
            f"Migración ternas→relaciones: {expandidas} filas nuevas, "
            f"{anuladas} ternas sin domicilio anuladas, "
            f"{sin_domicilio} clientes sin domicilio (id_cliente_domicilio=0 conservado)"
        )
        _append_migration(applied, failed, True, msg)
    except Exception as e:
        logger.exception("_migrar_ternas_vcm_a_cuaternas: %s", e)
        _append_migration(applied, failed, False, "Migración ternas→relaciones VCM", str(e))


def run_ecom_vendedor_cliente_marca_mysql(conn) -> Dict[str, Any]:
    """
    Tablas ``ecom_vendedor_cliente_marca`` (cuaterna + unique cliente+sucursal+marca activos)
    y ``ecom_usuario_viajante`` (mapeo usuario↔viajante).

    Aplica ``001`` (CREATE IF NOT EXISTS), ``002`` (columna sucursal + unique) y migración de
    ternas existentes sin domicilio.

    Ver ``docs/ecom/VENDEDOR_CLIENTE_MARCA.md``.
    """
    from django.apps import apps

    applied: List[str] = []
    failed: List[str] = []
    try:
        app_path = Path(apps.get_app_config("ecom").path)
    except LookupError:
        msg = "La app Django «ecom» no está instalada."
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    sql_path = app_path / "sql" / "001_ecom_vendedor_cliente_marca.sql"
    if not sql_path.is_file():
        msg = f"No se encontró el archivo {sql_path}"
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    cursor = conn.cursor()
    try:
        sql_content = sql_path.read_text(encoding="utf-8")
        raw_statements = _split_sql_statements(sql_content)
        for stmt in raw_statements:
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                cursor.execute(stmt)
        _append_migration(
            applied, failed, True, "DDL ecom vendedor-cliente-marca (001_ecom_vendedor_cliente_marca.sql)"
        )

        _aplicar_ddl_ecom_vcm_sucursal(cursor, applied, failed)
        _migrar_ternas_vcm_a_cuaternas(cursor, applied, failed)

        conn.commit()
    except Exception as e:
        logger.exception("run_ecom_vendedor_cliente_marca_mysql: %s", e)
        try:
            conn.rollback()
        except Exception:
            pass
        _append_migration(applied, failed, False, "DDL ecom_vendedor_cliente_marca", str(e))
    finally:
        try:
            cursor.close()
        except Exception:
            pass

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_vendedores_asignacion_mysql(conn) -> Dict[str, Any]:
    """
    Tablas ``vendedores_clientes_asignacion`` y ``vendedores_marcas_asignacion``,
    más claves en ``configuracion_ecom_conf`` / ``configuracion_ecom`` para elegir
    fuente legacy vs tabla en ecom.

    Ver ``docs/general/SPEC_VENDEDOR_ASIGNACION_VENTAS.md``.
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        if not _tabla_existe(cursor, "vendedores_clientes_asignacion"):
            cursor.execute(
                """
                CREATE TABLE vendedores_clientes_asignacion (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    id_vendedor INT NOT NULL COMMENT 'viajantes.CodViajante',
                    id_cliente INT NOT NULL COMMENT 'cliente.Codigo',
                    fecha_alta DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    fecha_mod DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                    usuario_mod VARCHAR(60) NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uk_vca_cliente (id_cliente),
                    INDEX idx_vca_vendedor (id_vendedor)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Asignación vendedor-cliente (Synap; alternativa a cliente.CodViajante)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE vendedores_clientes_asignacion")
        else:
            _append_migration(
                applied, failed, True, "vendedores_clientes_asignacion ya existe (omitido)"
            )

        if not _tabla_existe(cursor, "vendedores_marcas_asignacion"):
            cursor.execute(
                """
                CREATE TABLE vendedores_marcas_asignacion (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    id_vendedor INT NOT NULL COMMENT 'viajantes.CodViajante',
                    id_marca INT NOT NULL COMMENT 'marca.CodMarca',
                    fecha_alta DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    fecha_mod DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                    usuario_mod VARCHAR(60) NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uk_vma_marca (id_marca),
                    INDEX idx_vma_vendedor (id_vendedor)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Asignación vendedor-marca (Synap)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE vendedores_marcas_asignacion")
        else:
            _append_migration(
                applied, failed, True, "vendedores_marcas_asignacion ya existe (omitido)"
            )

        for row in _ECOM_FUENTE_VENDEDOR_CONFIG:
            _insertar_ecom_config_si_falta(cursor, "configuracion_ecom_conf", row, applied, failed)
            _insertar_ecom_config_si_falta(cursor, "configuracion_ecom", row, applied, failed)

        for row in _ECOM_AJUSTES_VENTAS_CONFIG:
            _insertar_ecom_config_si_falta(cursor, "configuracion_ecom_conf", row, applied, failed)
            _insertar_ecom_config_si_falta(cursor, "configuracion_ecom", row, applied, failed)

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_vendedores_asignacion_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# MPR — eliminar tablas OPT legacy lista_produccion_* (deprecación fuente única MySQL)
# ---------------------------------------------------------------------------

_TABLAS_LISTA_PRODUCCION_LEGACY = (
    "lista_produccion_historico",
    "lista_produccion_detalle",
    "lista_produccion_agrupada",
)


def run_mpr_drop_lista_produccion_legacy_mysql(conn) -> Dict[str, Any]:
    """
    Elimina las tablas ``lista_produccion_*`` del flujo OPT/OPP legacy.

    Destructivo e irreversible. Cualquier código Synap/VB6 que aún las consulte fallará
    hasta completar la migración al flujo MPR diario (ledgers ``mpr_*``).

    Orden: histórico → detalle → agrupada. Usa ``FOREIGN_KEY_CHECKS=0`` durante el DROP.
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        cursor.execute("SET FOREIGN_KEY_CHECKS=0")
        for logical in _TABLAS_LISTA_PRODUCCION_LEGACY:
            tbl = nombre_tabla_real(cursor, logical)
            if not tbl:
                applied.append(f"Omitido {logical} (no existe en esta base)")
                continue
            tq = tbl.replace("`", "``")
            try:
                cursor.execute(f"DROP TABLE IF EXISTS `{tq}`")
                applied.append(f"DROP TABLE {tbl}")
            except Exception as drop_err:
                failed.append(f"DROP TABLE {tbl}: {drop_err}")
        cursor.execute("SET FOREIGN_KEY_CHECKS=1")
        conn.commit()
    except Exception as e:
        conn.rollback()
        try:
            cursor.execute("SET FOREIGN_KEY_CHECKS=1")
            conn.commit()
        except Exception:
            pass
        logger.exception("run_mpr_drop_lista_produccion_legacy_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    msg = mensaje_final(applied, failed)
    if applied and not failed:
        msg += (
            " Las tablas OPT legacy fueron eliminadas. Revise rutas /mpr/opt/, ventana pack "
            "y reportes: el código que aún dependa de lista_produccion_* debe migrarse a mpr_*."
        )
    return {
        "success": len(failed) == 0,
        "message": msg,
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_ecom_jerarquia_aprobacion_mysql(conn) -> Dict[str, Any]:
    """
    Jerarquía comercial G->S->V, eventos de aprobación y columnas comerciales en ``comp_ped``.

    Ver change ecom-hub-movil-jerarquia-aprobacion (REQ-JER-01, REQ-APR-01 DDL).
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        if not _tabla_existe(cursor, "ecom_org_gerente_supervisor"):
            cursor.execute(
                """
                CREATE TABLE ecom_org_gerente_supervisor (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    cod_gerente INT NOT NULL COMMENT 'Snapshot CodViajante gerente',
                    cod_supervisor INT NOT NULL COMMENT 'Snapshot CodViajante supervisor',
                    id_usuario_gerente INT NULL COMMENT 'usuarios.id_usuario gerente seleccionado',
                    id_usuario_supervisor INT NULL COMMENT 'usuarios.id_usuario supervisor seleccionado',
                    activo VARCHAR(3) NOT NULL DEFAULT 'Si' COMMENT 'Si / No',
                    creado_en DATETIME NOT NULL,
                    actualizado_en DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_eogs_usuario_supervisor_activo (id_usuario_supervisor, activo),
                    INDEX idx_eogs_gerente (cod_gerente),
                    INDEX idx_eogs_supervisor (cod_supervisor)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Jerarquía Gerente->Supervisor (Synap ecom)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE ecom_org_gerente_supervisor")
        else:
            _append_migration(applied, failed, True, "ecom_org_gerente_supervisor ya existe (omitido)")

        if not _columna_existe(cursor, "ecom_org_gerente_supervisor", "id_usuario_gerente"):
            cursor.execute(
                """
                ALTER TABLE ecom_org_gerente_supervisor
                ADD COLUMN id_usuario_gerente INT NULL
                    COMMENT 'usuarios.id_usuario gerente seleccionado'
                """
            )
            _append_migration(
                applied, failed, True, "ecom_org_gerente_supervisor.id_usuario_gerente"
            )
        if not _columna_existe(cursor, "ecom_org_gerente_supervisor", "id_usuario_supervisor"):
            cursor.execute(
                """
                ALTER TABLE ecom_org_gerente_supervisor
                ADD COLUMN id_usuario_supervisor INT NULL
                    COMMENT 'usuarios.id_usuario supervisor seleccionado'
                """
            )
            _append_migration(
                applied, failed, True, "ecom_org_gerente_supervisor.id_usuario_supervisor"
            )
        tbl_eogs = nombre_tabla_real(cursor, "ecom_org_gerente_supervisor") or "ecom_org_gerente_supervisor"
        tbl_eogs_esc = tbl_eogs.replace("`", "``")
        # Los vínculos históricos solo se pueden identificar sin ambigüedad cuando
        # el CodViajante pertenece a un único usuario activo.
        cursor.execute(
            f"""
            UPDATE `{tbl_eogs_esc}` gs
            JOIN (
                SELECT CodViajante, MIN(id_usuario) AS id_usuario
                FROM usuarios
                WHERE (baja_usuario IS NULL OR baja_usuario <> 'Si')
                  AND CodViajante IS NOT NULL
                GROUP BY CodViajante
                HAVING COUNT(*) = 1
            ) u ON u.CodViajante = gs.cod_supervisor
            SET gs.id_usuario_supervisor = u.id_usuario
            WHERE gs.id_usuario_supervisor IS NULL
            """
        )
        _append_migration(applied, failed, True, "backfill id_usuario_supervisor GS no ambiguo")
        if _indice_existe(cursor, tbl_eogs, "uq_eogs_supervisor_activo"):
            cursor.execute(f"ALTER TABLE `{tbl_eogs_esc}` DROP INDEX uq_eogs_supervisor_activo")
            _append_migration(applied, failed, True, "DROP INDEX uq_eogs_supervisor_activo")
        if not _indice_existe(cursor, tbl_eogs, "uq_eogs_usuario_supervisor_activo"):
            cursor.execute(
                f"""
                ALTER TABLE `{tbl_eogs_esc}`
                ADD UNIQUE KEY uq_eogs_usuario_supervisor_activo
                    (id_usuario_supervisor, activo)
                """
            )
            _append_migration(applied, failed, True, "ADD UNIQUE uq_eogs_usuario_supervisor_activo")

        if not _tabla_existe(cursor, "ecom_org_supervisor_vendedor"):
            cursor.execute(
                """
                CREATE TABLE ecom_org_supervisor_vendedor (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    cod_supervisor INT NOT NULL COMMENT 'Snapshot CodViajante supervisor',
                    cod_vendedor INT NOT NULL COMMENT 'CodViajante vendedor',
                    id_usuario_supervisor INT NULL COMMENT 'usuarios.id_usuario supervisor seleccionado',
                    activo VARCHAR(3) NOT NULL DEFAULT 'Si' COMMENT 'Si / No',
                    creado_en DATETIME NOT NULL,
                    actualizado_en DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_eosv_usuario_vendedor_activo (id_usuario_supervisor, cod_vendedor, activo),
                    INDEX idx_eosv_supervisor (cod_supervisor),
                    INDEX idx_eosv_vendedor (cod_vendedor)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Jerarquía Supervisor->Vendedor (Synap ecom)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE ecom_org_supervisor_vendedor")
        else:
            _append_migration(applied, failed, True, "ecom_org_supervisor_vendedor ya existe (omitido)")

        if not _columna_existe(cursor, "ecom_org_supervisor_vendedor", "id_usuario_supervisor"):
            cursor.execute(
                """
                ALTER TABLE ecom_org_supervisor_vendedor
                ADD COLUMN id_usuario_supervisor INT NULL
                    COMMENT 'usuarios.id_usuario supervisor seleccionado'
                """
            )
            _append_migration(
                applied, failed, True, "ecom_org_supervisor_vendedor.id_usuario_supervisor"
            )

        tbl_eosv = nombre_tabla_real(cursor, "ecom_org_supervisor_vendedor") or "ecom_org_supervisor_vendedor"
        tbl_eosv_esc = tbl_eosv.replace("`", "``")
        if _indice_existe(cursor, tbl_eosv, "uq_eosv_vendedor_activo"):
            cursor.execute(f"ALTER TABLE `{tbl_eosv_esc}` DROP INDEX uq_eosv_vendedor_activo")
            _append_migration(applied, failed, True, "DROP INDEX uq_eosv_vendedor_activo")
        else:
            _append_migration(applied, failed, True, "uq_eosv_vendedor_activo ausente (omitido)")

        if _indice_existe(cursor, tbl_eosv, "uq_eosv_par_activo"):
            cursor.execute(f"ALTER TABLE `{tbl_eosv_esc}` DROP INDEX uq_eosv_par_activo")
            _append_migration(applied, failed, True, "DROP INDEX uq_eosv_par_activo")
        if not _indice_existe(cursor, tbl_eosv, "uq_eosv_usuario_vendedor_activo"):
            cursor.execute(
                f"""
                ALTER TABLE `{tbl_eosv_esc}`
                ADD UNIQUE KEY uq_eosv_usuario_vendedor_activo
                    (id_usuario_supervisor, cod_vendedor, activo)
                """
            )
            _append_migration(applied, failed, True, "ADD UNIQUE uq_eosv_usuario_vendedor_activo")
        else:
            _append_migration(applied, failed, True, "uq_eosv_usuario_vendedor_activo ya existe (omitido)")

        cursor.execute(
            f"""
            UPDATE `{tbl_eosv_esc}` sv
            JOIN (
                SELECT CodViajante, MIN(id_usuario) AS id_usuario
                FROM usuarios
                WHERE (baja_usuario IS NULL OR baja_usuario <> 'Si')
                  AND CodViajante IS NOT NULL
                GROUP BY CodViajante
                HAVING COUNT(*) = 1
            ) u ON u.CodViajante = sv.cod_supervisor
            SET sv.id_usuario_supervisor = u.id_usuario
            WHERE sv.id_usuario_supervisor IS NULL
            """
        )
        _append_migration(applied, failed, True, "backfill id_usuario_supervisor SV no ambiguo")

        if not _tabla_existe(cursor, "ecom_aprobacion_evento"):
            cursor.execute(
                """
                CREATE TABLE ecom_aprobacion_evento (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    codigo_movimiento INT NOT NULL COMMENT 'comp_ped.CodigoMovimiento',
                    accion VARCHAR(20) NOT NULL DEFAULT '-' COMMENT 'solicitud|aprobado|rechazado',
                    regla_disparo VARCHAR(40) NOT NULL DEFAULT '-',
                    cod_solicita INT NULL,
                    cod_resuelve INT NULL,
                    motivo VARCHAR(255) NOT NULL DEFAULT '-',
                    creado_en DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    INDEX idx_eae_cod_mov (codigo_movimiento),
                    INDEX idx_eae_solicita (cod_solicita),
                    INDEX idx_eae_resuelve (cod_resuelve)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Auditoría aprobación comercial de pedidos (Synap ecom)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE ecom_aprobacion_evento")
        else:
            _append_migration(applied, failed, True, "ecom_aprobacion_evento ya existe (omitido)")

        tbl_cp = nombre_tabla_real(cursor, "comp_ped")
        if tbl_cp:
            t_cp = tbl_cp.replace("`", "``")
            if not _columna_existe(cursor, tbl_cp, "estado_aprobacion_comercial"):
                cursor.execute(
                    f"""
                    ALTER TABLE `{t_cp}`
                    ADD COLUMN estado_aprobacion_comercial VARCHAR(20) NOT NULL DEFAULT '-'
                        COMMENT 'Comercial: -|pendiente|aprobado|rechazado'
                    """
                )
                _append_migration(applied, failed, True, f"{tbl_cp}.estado_aprobacion_comercial")
            if not _columna_existe(cursor, tbl_cp, "aprobador_codviajante"):
                cursor.execute(
                    f"""
                    ALTER TABLE `{t_cp}`
                    ADD COLUMN aprobador_codviajante INT NULL
                        COMMENT 'CodViajante que resolvió aprobación comercial'
                    """
                )
                _append_migration(applied, failed, True, f"{tbl_cp}.aprobador_codviajante")
            if not _columna_existe(cursor, tbl_cp, "aprobacion_fecha"):
                cursor.execute(
                    f"""
                    ALTER TABLE `{t_cp}`
                    ADD COLUMN aprobacion_fecha DATETIME NULL
                    """
                )
                _append_migration(applied, failed, True, f"{tbl_cp}.aprobacion_fecha")
            if not _columna_existe(cursor, tbl_cp, "aprobacion_motivo"):
                cursor.execute(
                    f"""
                    ALTER TABLE `{t_cp}`
                    ADD COLUMN aprobacion_motivo VARCHAR(255) NOT NULL DEFAULT '-'
                    """
                )
                _append_migration(applied, failed, True, f"{tbl_cp}.aprobacion_motivo")

        conn.commit()

        for row in _ECOM_AJUSTES_VENTAS_CONFIG:
            key = row.get("key_permiso", "")
            if key in (
                "ecom_workflow_jerarquia_comercial",
                "ecom_aprobacion_pedidos_activa",
                "ecom_aprobacion_umbral_monto",
                "ecom_aprobacion_umbral_desc_pie",
                "ecom_aprobacion_umbral_desc_renglon",
                "ecom_objetivos_en_pedidos",
                "ecom_backorder_en_pedidos",
            ):
                _insertar_ecom_config_si_falta(
                    cursor, "configuracion_ecom_conf", row, applied, failed
                )
                _insertar_ecom_config_si_falta(
                    cursor, "configuracion_ecom", row, applied, failed
                )

        conn.commit()

        # Backfill idempotente JSON->org (no borra claves legacy)
        try:
            from ecom.services.jerarquia_comercial import backfill_carteras_desde_config

            cursor.execute("SELECT DATABASE()")
            db_row = cursor.fetchone()
            base_name = ""
            if db_row:
                base_name = str(
                    db_row[0] if not isinstance(db_row, dict) else list(db_row.values())[0] or ""
                )
            if base_name:
                bf = backfill_carteras_desde_config(base_name, dry_run=False)
                if bf.get("ok"):
                    _append_migration(
                        applied,
                        failed,
                        True,
                        f"backfill carteras JSON->org (sv={bf.get('vinculos_sv', 0)})",
                    )
                else:
                    _append_migration(
                        applied,
                        failed,
                        False,
                        "backfill carteras JSON->org",
                        str(bf.get("error") or "error"),
                    )
        except Exception as bf_exc:
            logger.warning("run_ecom_jerarquia_aprobacion: backfill omitido: %s", bf_exc)
            _append_migration(applied, failed, True, "backfill carteras JSON->org (omitido)")

    except Exception as e:
        conn.rollback()
        logger.exception("run_ecom_jerarquia_aprobacion_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_ecom_credito_pedidos_mysql(conn) -> Dict[str, Any]:
    """
    Workflow crédito pedidos: políticas, evaluación, eventos Finanzas, plantillas y avisos.

    Ver change workflow-limite-credito-pedidos (REQ crédito DDL, ADR 1/7/9).
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    try:
        if not _tabla_existe(cursor, "ecom_credito_politica"):
            cursor.execute(
                """
                CREATE TABLE ecom_credito_politica (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    id_cliente INT NOT NULL DEFAULT 0
                        COMMENT '0 = política default empresa; >0 cliente específico',
                    canal VARCHAR(10) NOT NULL DEFAULT 'PED'
                        COMMENT 'PED | PRE',
                    limite_dias INT NULL COMMENT 'Días mora permitidos; NULL = sin control días',
                    capa_cxc VARCHAR(3) NOT NULL DEFAULT 'Si',
                    capa_ped_abiertos VARCHAR(3) NOT NULL DEFAULT 'Si',
                    capa_remitos_nf VARCHAR(3) NOT NULL DEFAULT 'No',
                    capa_cheques VARCHAR(3) NOT NULL DEFAULT 'No',
                    capa_doc_actual VARCHAR(3) NOT NULL DEFAULT 'Si',
                    incluir_mora VARCHAR(3) NOT NULL DEFAULT 'Si',
                    sla_horas INT NULL COMMENT 'Override SLA avisos; NULL = config empresa',
                    activo VARCHAR(3) NOT NULL DEFAULT 'Si',
                    creado_en DATETIME NOT NULL,
                    actualizado_en DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    INDEX idx_ecp_cliente_canal (id_cliente, canal),
                    INDEX idx_ecp_activo (activo)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Políticas crédito por cliente/canal (Synap ecom)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE ecom_credito_politica")
        else:
            _append_migration(applied, failed, True, "ecom_credito_politica ya existe (omitido)")

        if not _tabla_existe(cursor, "ecom_credito_evaluacion"):
            cursor.execute(
                """
                CREATE TABLE ecom_credito_evaluacion (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    codigo_movimiento INT NOT NULL COMMENT 'comp_ped.CodigoMovimiento',
                    id_cliente INT NOT NULL,
                    canal VARCHAR(10) NOT NULL DEFAULT 'PED',
                    autorizacion VARCHAR(20) NOT NULL DEFAULT '-'
                        COMMENT 'Autorizado | No Autorizado',
                    motivos VARCHAR(255) NOT NULL DEFAULT '-',
                    limite DECIMAL(18, 2) NULL,
                    exposicion DECIMAL(18, 2) NULL,
                    disponible DECIMAL(18, 2) NULL,
                    dias_atraso INT NULL,
                    capas_json TEXT NULL,
                    semaforo VARCHAR(10) NOT NULL DEFAULT 'verde'
                        COMMENT 'verde | ambar | rojo',
                    creado_en DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    INDEX idx_ece_cod_mov (codigo_movimiento),
                    INDEX idx_ece_cliente (id_cliente),
                    INDEX idx_ece_creado (creado_en)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Snapshot evaluación crédito por PED (Synap ecom)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE ecom_credito_evaluacion")
        else:
            _append_migration(applied, failed, True, "ecom_credito_evaluacion ya existe (omitido)")

        if not _tabla_existe(cursor, "ecom_credito_evento"):
            cursor.execute(
                """
                CREATE TABLE ecom_credito_evento (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    codigo_movimiento INT NOT NULL COMMENT 'comp_ped.CodigoMovimiento',
                    accion VARCHAR(20) NOT NULL DEFAULT '-'
                        COMMENT 'solicitud|aprobado|rechazado',
                    cod_solicita INT NULL,
                    cod_resuelve INT NULL,
                    motivo VARCHAR(255) NOT NULL DEFAULT '-',
                    creado_en DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    INDEX idx_ecev_cod_mov (codigo_movimiento),
                    INDEX idx_ecev_resuelve (cod_resuelve)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Auditoría aprobación Finanzas crédito (Synap ecom)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE ecom_credito_evento")
        else:
            _append_migration(applied, failed, True, "ecom_credito_evento ya existe (omitido)")

        if not _tabla_existe(cursor, "ecom_credito_plantilla_aviso"):
            cursor.execute(
                """
                CREATE TABLE ecom_credito_plantilla_aviso (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    id_cliente INT NULL COMMENT 'NULL = plantilla default empresa',
                    canal VARCHAR(10) NOT NULL DEFAULT 'PED',
                    tipo_aviso VARCHAR(40) NOT NULL DEFAULT '-'
                        COMMENT 'pedido_bloqueado|cobranza|...',
                    asunto VARCHAR(255) NOT NULL DEFAULT '-',
                    cuerpo TEXT NULL,
                    activo VARCHAR(3) NOT NULL DEFAULT 'Si',
                    creado_en DATETIME NOT NULL,
                    actualizado_en DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    INDEX idx_ecpa_cliente_canal (id_cliente, canal),
                    INDEX idx_ecpa_tipo (tipo_aviso)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Plantillas aviso/cobranza crédito (Synap ecom)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE ecom_credito_plantilla_aviso")
        else:
            _append_migration(
                applied, failed, True, "ecom_credito_plantilla_aviso ya existe (omitido)"
            )

        if not _tabla_existe(cursor, "ecom_credito_aviso_log"):
            cursor.execute(
                """
                CREATE TABLE ecom_credito_aviso_log (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    id_cliente INT NOT NULL,
                    tipo_aviso VARCHAR(40) NOT NULL DEFAULT '-',
                    canal VARCHAR(10) NOT NULL DEFAULT 'PED',
                    codigo_movimiento INT NULL
                        COMMENT 'Dedup por PED para pedido_bloqueado',
                    enviado_en DATETIME NOT NULL,
                    PRIMARY KEY (id),
                    INDEX idx_ecal_dedup (id_cliente, tipo_aviso, canal, enviado_en),
                    INDEX idx_ecal_ped (codigo_movimiento, tipo_aviso)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                COMMENT='Log anti-ruido avisos crédito (Synap ecom)'
                """
            )
            _append_migration(applied, failed, True, "CREATE TABLE ecom_credito_aviso_log")
        else:
            _append_migration(applied, failed, True, "ecom_credito_aviso_log ya existe (omitido)")

        tbl_cp = nombre_tabla_real(cursor, "comp_ped")
        if tbl_cp:
            t_cp = tbl_cp.replace("`", "``")
            if not _columna_existe(cursor, tbl_cp, "credito_hold_prep"):
                cursor.execute(
                    f"""
                    ALTER TABLE `{t_cp}`
                    ADD COLUMN credito_hold_prep VARCHAR(3) NOT NULL DEFAULT 'No'
                        COMMENT 'Si: bloquea preparación hasta liberación Finanzas'
                    """
                )
                _append_migration(applied, failed, True, f"{tbl_cp}.credito_hold_prep")
            if not _columna_existe(cursor, tbl_cp, "estado_credito_finanzas"):
                cursor.execute(
                    f"""
                    ALTER TABLE `{t_cp}`
                    ADD COLUMN estado_credito_finanzas VARCHAR(20) NOT NULL DEFAULT '-'
                        COMMENT 'Finanzas: -|pendiente|aprobado|rechazado'
                    """
                )
                _append_migration(applied, failed, True, f"{tbl_cp}.estado_credito_finanzas")

        conn.commit()

        for row in _ECOM_CREDITO_PEDIDOS_CONFIG:
            _insertar_ecom_config_si_falta(
                cursor, "configuracion_ecom_conf", row, applied, failed
            )
            _insertar_ecom_config_si_falta(
                cursor, "configuracion_ecom", row, applied, failed
            )

        conn.commit()

    except Exception as e:
        conn.rollback()
        logger.exception("run_ecom_credito_pedidos_mysql: %s", e)
        failed.append(str(e))
    finally:
        cursor.close()

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


# ---------------------------------------------------------------------------
# Registro para la UI y ejecución selectiva
# ---------------------------------------------------------------------------

ProviderFn = Callable[[Any], Dict[str, Any]]

def run_stock_inv_fisico_tables_mysql(conn) -> Dict[str, Any]:
    """
    Crea ``inv_fisico_campana``, ``inv_fisico_linea`` e ``inv_fisico_evento`` en la base de la empresa.

    Inventario físico Synap (conteo ciego, sync offline). Idempotente; tablas nuevas.
    Fuente: ``stock/sql/001_inv_fisico_tables.sql``.
    """
    from django.apps import apps

    applied: List[str] = []
    failed: List[str] = []
    try:
        app_path = Path(apps.get_app_config("stock").path)
    except LookupError:
        msg = "La app Django «stock» no está instalada."
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    sql_path = app_path / "sql" / "001_inv_fisico_tables.sql"
    if not sql_path.is_file():
        msg = f"No se encontró el archivo {sql_path}"
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    cursor = conn.cursor()
    try:
        sql_content = sql_path.read_text(encoding="utf-8")
        raw_statements = _split_sql_statements(sql_content)
        for stmt in raw_statements:
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                cursor.execute(stmt)
        _append_migration(
            applied,
            failed,
            True,
            "DDL inventario físico Synap (001_inv_fisico_tables.sql)",
        )
        if not columna_existe(cursor, "inv_fisico_campana", "contadores_json"):
            cursor.execute(
                "ALTER TABLE inv_fisico_campana ADD COLUMN contadores_json TEXT NULL "
                "COMMENT 'JSON array id_usuario contadores asignados'"
            )
            _append_migration(applied, failed, True, "inv_fisico_campana.contadores_json")

        sql_path_002 = app_path / "sql" / "002_inv_fisico_ajuste_post_snapshot.sql"
        if sql_path_002.is_file():
            sql_content_002 = sql_path_002.read_text(encoding="utf-8")
            for stmt in _split_sql_statements(sql_content_002):
                stmt = _sc_sql_strip_leading_comments(stmt)
                if stmt:
                    cursor.execute(stmt)
            _append_migration(
                applied,
                failed,
                True,
                "DDL inventario físico Synap (002_inv_fisico_ajuste_post_snapshot.sql)",
            )
        columnas_linea_ajuste = (
            ("ajuste_sistema", "DECIMAL(18, 4) NULL COMMENT 'Neto movimientos post-snapshot (privado)'"),
            ("ajuste_manual", "DECIMAL(18, 4) NULL COMMENT 'Override supervisor (privado)'"),
            ("ajuste_manual_usuario", "INT NULL"),
            ("ajuste_manual_fecha", "DATETIME NULL"),
            ("ajuste_calculado_at", "DATETIME NULL"),
            ("saldo_actual_ref", "DECIMAL(18, 4) NULL COMMENT 'stock_deposito.saldo al recalcular (control descuadre)'"),
            ("diferencia_real", "DECIMAL(18, 4) NULL COMMENT 'Contado - (snapshot + ajuste efectivo) (privado)'"),
        )
        for col_name, col_def in columnas_linea_ajuste:
            if not columna_existe(cursor, "inv_fisico_linea", col_name):
                cursor.execute(
                    f"ALTER TABLE inv_fisico_linea ADD COLUMN {col_name} {col_def}"
                )
                _append_migration(applied, failed, True, f"inv_fisico_linea.{col_name}")

        cursor.close()
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_stock_inv_fisico_tables_mysql: %s", e)
        failed.append(str(e))
        try:
            cursor.close()
        except Exception:
            pass

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_stock_prep_cajas_mysql(conn) -> Dict[str, Any]:
    """Crea las tablas propias del armado de cajas previo al control VB6."""
    from django.apps import apps

    applied: List[str] = []
    failed: List[str] = []
    try:
        sql_path = Path(apps.get_app_config("stock").path) / "sql" / "003_prep_cajas_synap.sql"
        with conn.cursor() as cursor:
            for statement in _split_sql_statements(sql_path.read_text(encoding="utf-8")):
                statement = _sc_sql_strip_leading_comments(statement)
                if statement:
                    cursor.execute(statement)
            cursor.execute("SHOW COLUMNS FROM synap_prep_caja LIKE 'numero_caja_vigente'")
            if not cursor.fetchone():
                cursor.execute(
                    """ALTER TABLE synap_prep_caja
                       ADD COLUMN numero_caja_vigente INT GENERATED ALWAYS AS
                         (CASE WHEN estado='Anulada' THEN NULL ELSE numero_caja END) VIRTUAL,
                       DROP INDEX uq_synap_prep_numero,
                       ADD UNIQUE KEY uq_synap_prep_numero_vigente
                         (codigo_movimiento_prep,numero_caja_vigente)"""
                )
        conn.commit()
        applied.append("Tablas de cajas y numeración reiniciable por preparación")
    except Exception as exc:
        conn.rollback()
        logger.exception("run_stock_prep_cajas_mysql: %s", exc)
        failed.append(str(exc))
    return {
        "success": not failed,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_stock_indice_fechacontrol_mysql(conn) -> Dict[str, Any]:
    """
    Índice compuesto ``(CodDeposito, FechaControl)`` en tabla legacy ``stock``.

    Acelera el cálculo de ajuste post-snapshot del inventario físico Synap.
    Proveedor separado por posible demora en tablas grandes.
    """
    from core.services.legacy_mysql_schema.helpers import nombre_tabla_real

    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    idx_name = "idx_stock_dep_fechactrl"
    try:
        tbl_stock = nombre_tabla_real(cursor, "stock")
        if not tbl_stock:
            _append_migration(applied, failed, False, idx_name, "Tabla stock no encontrada.")
        elif not indice_existe(cursor, tbl_stock, idx_name):
            t = tbl_stock.replace("`", "``")
            cursor.execute(
                f"CREATE INDEX `{idx_name}` ON `{t}` (CodDeposito, FechaControl)"
            )
            _append_migration(applied, failed, True, f"CREATE INDEX {idx_name} en {tbl_stock}")
        else:
            _append_migration(applied, failed, True, f"{idx_name} ya existe (omitido)")
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_stock_indice_fechacontrol_mysql: %s", e)
        _append_migration(applied, failed, False, idx_name, str(e))
    finally:
        try:
            cursor.close()
        except Exception:
            pass

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_cont_asiento_recalc_corrido_index_mysql(conn) -> Dict[str, Any]:
    """
    Índice compuesto para el recálculo set-based del corrido Libro Mayor
    (``cont_recalculo_service._recalcular_saldo_asiento_setbased``).
    """
    applied: List[str] = []
    failed: List[str] = []
    cursor = conn.cursor()
    idx_name = "idx_cont_asiento_recalc_corrido"
    try:
        if not indice_existe(cursor, "cont_asiento", idx_name):
            cursor.execute(
                "CREATE INDEX `{}` ON `cont_asiento` "
                "(id_ejercicio, id_pc, fecha_asiento, nro_asiento, id_asiento)".format(idx_name)
            )
            _append_migration(applied, failed, True, f"CREATE INDEX {idx_name} en cont_asiento")
        else:
            _append_migration(applied, failed, True, f"{idx_name} ya existe (omitido)")
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_cont_asiento_recalc_corrido_index_mysql: %s", e)
        _append_migration(applied, failed, False, idx_name, str(e))
    finally:
        try:
            cursor.close()
        except Exception:
            pass

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_contabilidad_audit_correccion_log_mysql(conn) -> Dict[str, Any]:
    """
    Crea ``cont_audit_correccion_lote`` y ``cont_audit_correccion`` en la base de la empresa.

    Trazabilidad del apply Fase 3 (auditoría contable Synap). Idempotente; no altera tablas
    ``cont_*`` existentes. Fuente: ``contabilidad_audit/sql/cont_audit_correccion_log.sql``.
    """
    from django.apps import apps

    applied: List[str] = []
    failed: List[str] = []
    try:
        app_path = Path(apps.get_app_config("contabilidad_audit").path)
    except LookupError:
        msg = "La app Django «contabilidad_audit» no está instalada."
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    sql_path = app_path / "sql" / "cont_audit_correccion_log.sql"
    if not sql_path.is_file():
        msg = f"No se encontró el archivo {sql_path}"
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    cursor = conn.cursor()
    try:
        sql_content = sql_path.read_text(encoding="utf-8")
        raw_statements = _split_sql_statements(sql_content)
        for stmt in raw_statements:
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                cursor.execute(stmt)
        _append_migration(
            applied,
            failed,
            True,
            "DDL log corrección contable (cont_audit_correccion_log.sql)",
        )
        cursor.close()
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_contabilidad_audit_correccion_log_mysql: %s", e)
        failed.append(str(e))
        try:
            cursor.close()
        except Exception:
            pass

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


def run_cotizacion_historial_mysql(conn) -> Dict[str, Any]:
    """
    Crea ``cotizacion_historial`` en la base de la empresa (historial diario TC dólar).

    Idempotente. Fuente: ``contabilidad_audit/sql/cotizacion_historial.sql``.
    """
    from django.apps import apps

    applied: List[str] = []
    failed: List[str] = []
    try:
        app_path = Path(apps.get_app_config("contabilidad_audit").path)
    except LookupError:
        msg = "La app Django «contabilidad_audit» no está instalada."
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    sql_path = app_path / "sql" / "cotizacion_historial.sql"
    if not sql_path.is_file():
        msg = f"No se encontró el archivo {sql_path}"
        return {
            "success": False,
            "message": msg,
            "migrations_applied": [],
            "migrations_failed": [msg],
        }

    cursor = conn.cursor()
    try:
        sql_content = sql_path.read_text(encoding="utf-8")
        raw_statements = _split_sql_statements(sql_content)
        for stmt in raw_statements:
            stmt = _sc_sql_strip_leading_comments(stmt)
            if stmt:
                cursor.execute(stmt)
        _append_migration(
            applied,
            failed,
            True,
            "DDL cotizacion_historial (cotizacion_historial.sql)",
        )
        cursor.close()
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("run_cotizacion_historial_mysql: %s", e)
        failed.append(str(e))
        try:
            cursor.close()
        except Exception:
            pass

    return {
        "success": len(failed) == 0,
        "message": mensaje_final(applied, failed),
        "migrations_applied": applied,
        "migrations_failed": failed,
    }


PROVIDER_REGISTRY: List[Dict[str, Any]] = [
    {
        "id": "tiendanube_integration",
        "title": "Integración Tienda Nube",
        "description": (
            "Columnas id_tiendanube en cliente, articulo y comp_ped para sincronización "
            "con Tienda Nube / Nuvemshop."
        ),
        "risk": "bajo",
        "run": run_tiendanube_integration_mysql,
    },
    {
        "id": "mpr_deposito_articulo",
        "title": "MPR — depósito y artículo",
        "description": (
            "Columnas deposito.suma_stock, deposito.tipo_mpr (configuración por tipo MPR) y "
            "articulo.stock_reserva. Ver docs/mpr/SCHEMA_MPR_ADMINISTRANET92.md y "
            "docs/mpr/sql/ALTER_deposito_tipo_mpr.sql."
        ),
        "risk": "bajo",
        "run": run_mpr_deposito_articulo_mysql,
    },
    {
        "id": "mpr_core_tables",
        "title": "MPR — tablas core Synap (ledgers MySQL)",
        "description": (
            "Crea las tablas mpr_* en la base de la empresa (``001_mpr_core_tables.sql`` y alters): "
            "mpr_config, mpr_turno, mpr_roster_dia, mpr_envio_produccion, mpr_parte, "
            "mpr_parte_linea, mpr_parte_ajuste, mpr_transicion_lote, mpr_articulo_armado_surtido, "
            "mpr_armado_lote, mpr_armado_surtido_movimiento, mpr_armado_surtido_linea, "
            "mpr_imputacion_armado, mpr_clasificacion_borrador, mpr_clasificacion_borrador_linea, "
            "mpr_armado_lote_item, mpr_armado_lote_item_linea. "
            "Incluye alters de fecha_realizado/estado en mpr_armado_lote (007). "
            "Fuente única AdministraNET; sin columna base_empresa. "
            "Equivalente a ``manage.py apply_mpr_core_tables``. "
            "Ver docs/mpr/PLAN_MIGRACION_MPR_MYSQL_FUENTE_UNICA.md."
        ),
        "risk": "medio",
        "run": run_mpr_core_tables_mysql,
    },
    {
        "id": "mpr_maquina_linea_trazabilidad",
        "title": "MPR — máquina/línea/trazabilidad",
        "description": (
            "Crea tablas de trazabilidad por máquina/línea/operario "
            "(``003_mpr_maquina_linea_tables.sql``): mpr_linea, mpr_maquina, mpr_maquina_linea, "
            "mpr_maquina_articulo, mpr_operario_linea, mpr_operario_usuario. Extiende el ledger de "
            "partes (estado/origen/gap/máquina) y el roster (override de línea) de forma idempotente "
            "(equivalente a ``004_mpr_parte_maquina_gap.sql``). "
            "Ver openspec/changes/mpr-trazabilidad-maquina-linea-operario/design.md."
        ),
        "risk": "medio",
        "run": run_mpr_maquina_linea_mysql,
    },
    {
        "id": "mpr_roster_multi_turno",
        "title": "MPR — roster multi-turno (UK fecha+operario+turno)",
        "description": (
            "Amplía la unicidad de ``mpr_roster_dia`` a "
            "``uk_mpr_roster_fecha_operario_turno (fecha, id_operario, id_mpr_turno)`` "
            "sin borrar ni reescribir filas existentes. "
            "Equivalente documentado en ``mpr/sql/005_mpr_roster_multi_turno_uk.sql``. "
            "Ver docs/mpr/DISENO_ROSTER_OVERRIDE_LINEA_Y_MULTI_TURNO.md §5."
        ),
        "risk": "medio",
        "run": run_mpr_roster_multi_turno_mysql,
    },
    {
        "id": "mpr_roster_lineas_apoyo",
        "title": "MPR — líneas de apoyo por operario y turno",
        "description": (
            "Crea el detalle de líneas de apoyo sin alterar la principal ni el roster existente. "
            "Requiere primero tablas core, máquina/línea y roster multi-turno."
        ),
        "risk": "bajo",
        "run": run_mpr_roster_lineas_apoyo_mysql,
    },
    {
        "id": "mpr_drop_lista_produccion_legacy",
        "title": "MPR — eliminar tablas OPT legacy (lista_produccion_*)",
        "description": (
            "DROP irreversible de lista_produccion_historico, lista_produccion_detalle y "
            "lista_produccion_agrupada. Expone dependencias de código no migrado al flujo MPR diario. "
            "Equivalente CLI: ``manage.py drop_mpr_lista_produccion_legacy <base_empresa> --confirm``. "
            "Ver docs/mpr/PLAN_MIGRACION_MPR_MYSQL_FUENTE_UNICA.md."
        ),
        "risk": "alto",
        "run": run_mpr_drop_lista_produccion_legacy_mysql,
    },
    {
        "id": "self_checkout_core_tables",
        "title": "Self-checkout — tablas MySQL (kiosco, carrito, sesión)",
        "description": (
            "Crea las tablas self_checkout_* en la base de la empresa (``001_self_checkout_tables.sql``) "
            "y columnas posteriores necesarias para el alta de kioscos y TPV (enviar_factura_email, modo_tpv, "
            "columnas en ítems de carrito). Equivale a ``create_self_checkout_tables`` + alters 003/005. "
            "Ver self_checkout/README.md."
        ),
        "risk": "bajo",
        "run": run_self_checkout_core_tables_mysql,
    },
    {
        "id": "synap_permisos_tables",
        "title": "Synap — permisos y roles (synap_*)",
        "description": (
            "Crea las tablas synap_permiso, synap_rol, synap_rol_permiso y synap_puesto_rol "
            "en la base de la empresa (``001_synap_permisos_tables.sql``) y siembra el catálogo "
            "de permisos Synap desde PERMISOS_POR_MODULO. Independiza los permisos de Synap de "
            "las tablas VB6 compartidas (permiso_sistema/permiso_sistema_puesto); no escribe en ellas. "
            "Equivalente a ``manage.py apply_synap_permisos_tables``. "
            "Ver openspec/changes/permisos-roles-synap-independientes/design.md."
        ),
        "risk": "bajo",
        "run": run_synap_permisos_tables_mysql,
    },
    {
        "id": "permisos_sistema_mod_precio_pedido",
        "title": "Ventas — permiso precio de línea en pedido",
        "description": (
            "Añade permisos_sistema.mod_precio_pedido (Si/No, default No) para habilitar "
            "por puesto la edición de precio de línea en pedido masivo/simple. "
            "Se gestiona en Archivo → Permiso en sistema."
        ),
        "risk": "bajo",
        "run": run_permisos_sistema_mod_precio_pedido_mysql,
    },
    {
        "id": "cont_asiento_recalc_corrido_index",
        "title": "Contabilidad — índice recálculo corrido Libro Mayor",
        "description": (
            "Crea ``idx_cont_asiento_recalc_corrido`` en ``cont_asiento`` "
            "(id_ejercicio, id_pc, fecha_asiento, nro_asiento, id_asiento) "
            "para acelerar el recálculo set-based de ``saldo_asiento``."
        ),
        "risk": "bajo",
        "run": run_cont_asiento_recalc_corrido_index_mysql,
    },
    {
        "id": "contabilidad_audit_correccion_log",
        "title": "Contabilidad — log de corrección (cont_audit_correccion)",
        "description": (
            "Crea ``cont_audit_correccion_lote`` y ``cont_audit_correccion`` "
            "(trazabilidad de recálculo Fase 3). Tablas nuevas; no toca cont_*. "
            "Equivalente a ``manage.py apply_contabilidad_audit_correccion_log``."
        ),
        "risk": "bajo",
        "run": run_contabilidad_audit_correccion_log_mysql,
    },
    {
        "id": "cotizacion_historial",
        "title": "Cotización — historial diario (cotizacion_historial)",
        "description": (
            "Crea ``cotizacion_historial`` (serie diaria TC dólar, UNIQUE id_cotizacion+fecha). "
            "Fuente: ``contabilidad_audit/sql/cotizacion_historial.sql``. "
            "Ver docs/mpr/best/PLAN_COTIZACION_BCRA_SYNAP.md."
        ),
        "risk": "bajo",
        "run": run_cotizacion_historial_mysql,
    },
    {
        "id": "stock_inv_fisico_tables",
        "title": "Inventario físico Synap",
        "description": (
            "Crea ``inv_fisico_campana``, ``inv_fisico_linea`` e ``inv_fisico_evento`` "
            "(conteo ciego, sync offline, ledger idempotente). "
            "Incluye columnas de ajuste post-snapshot y ``inv_fisico_ajuste_auditoria``. "
            "Fuente: ``stock/sql/001_inv_fisico_tables.sql`` y ``002_inv_fisico_ajuste_post_snapshot.sql``. "
            "Ver openspec/changes/stock-inventario-fisico/design.md."
        ),
        "risk": "medio",
        "run": run_stock_inv_fisico_tables_mysql,
    },
    {
        "id": "stock_prep_cajas_synap",
        "title": "Stock — cajas por preparación de pedidos",
        "description": (
            "Crea las tablas de armado previo de cajas, reserva de operador, lecturas y numeración reiniciable por "
            "preparación. No modifica el control de salida VB6. "
            "Fuente: stock/sql/003_prep_cajas_synap.sql."
        ),
        "risk": "medio",
        "run": run_stock_prep_cajas_mysql,
    },
    {
        "id": "stock_indice_fechacontrol",
        "title": "Stock — índice FechaControl por depósito",
        "description": (
            "Crea ``idx_stock_dep_fechactrl`` en ``stock`` "
            "(CodDeposito, FechaControl) para acelerar el ajuste post-snapshot "
            "del inventario físico Synap."
        ),
        "risk": "medio",
        "run": run_stock_indice_fechacontrol_mysql,
    },
    {
        "id": "viajantes_objetivos_ventas",
        "title": "Objetivos de venta (cabecera + detalle)",
        "description": (
            "Tablas ``viajantes_objetivos_periodo`` (intervalo y anulado Si/No) y "
            "``viajantes_objetivos_ventas`` (detalle por cliente; ``id_periodo`` opcional en datos heredados)."
        ),
        "risk": "bajo",
        "run": run_viajantes_objetivos_ventas_mysql,
    },
    {
        "id": "vendedores_asignacion",
        "title": "Ventas — asignación vendedor-cliente / vendedor-marca",
        "description": (
            "Tablas ``vendedores_clientes_asignacion`` y ``vendedores_marcas_asignacion``, "
            "y claves ``ecom_fuente_vendedor_cliente`` / ``ecom_fuente_vendedor_marca`` "
            "(legacy | tabla) en configuracion_ecom_conf y configuracion_ecom."
        ),
        "risk": "bajo",
        "run": run_vendedores_asignacion_mysql,
    },
    {
        "id": "ecom_vendedor_cliente_marca",
        "title": "E-com — relación Vendedor→Cliente→Sucursal→Marca (+ usuario↔viajante)",
        "description": (
            "Tablas ``ecom_vendedor_cliente_marca`` (unique activo id_cliente+id_cliente_domicilio+CodMarca) "
            "y ``ecom_usuario_viajante``. Migra ternas sin sucursal a relaciones por domicilio activo. "
            "Pedido masivo por sucursales / filtro catálogo. Ver docs/ecom/VENDEDOR_CLIENTE_MARCA.md."
        ),
        "risk": "bajo",
        "run": run_ecom_vendedor_cliente_marca_mysql,
    },
    {
        "id": "ecom_jerarquia_aprobacion",
        "title": "E-com — jerarquía comercial y aprobación de pedidos",
        "description": (
            "Tablas ``ecom_org_gerente_supervisor``, ``ecom_org_supervisor_vendedor``, "
            "``ecom_aprobacion_evento``; columnas comerciales en ``comp_ped``; "
            "backfill idempotente desde ``ecom_vendedores_a_cargo_*`` JSON."
        ),
        "risk": "bajo",
        "run": run_ecom_jerarquia_aprobacion_mysql,
    },
    {
        "id": "ecom_credito_pedidos",
        "title": "E-com — workflow crédito en pedidos",
        "description": (
            "Tablas ``ecom_credito_politica``, ``ecom_credito_evaluacion``, "
            "``ecom_credito_evento``, ``ecom_credito_plantilla_aviso``, ``ecom_credito_aviso_log``; "
            "columnas ``comp_ped.credito_hold_prep`` y ``estado_credito_finanzas``; "
            "flags ``ecom_credito_pedidos_activa``, hold prep y SLA avisos (default 24 h)."
        ),
        "risk": "bajo",
        "run": run_ecom_credito_pedidos_mysql,
    },
]


def run_provider_by_id(provider_id: str, conn) -> Dict[str, Any]:
    for p in PROVIDER_REGISTRY:
        if p["id"] == provider_id:
            t0 = time.monotonic()
            logger.info(
                "legacy_mysql_schema: inicio proveedor id=%s title=%s",
                p["id"],
                p.get("title"),
            )
            r = p["run"](conn)
            logger.info(
                "legacy_mysql_schema: fin proveedor id=%s success=%s duracion_s=%.2f",
                p["id"],
                r.get("success"),
                time.monotonic() - t0,
            )
            return r
    return {
        "success": False,
        "message": f"Proveedor desconocido: {provider_id}",
        "migrations_applied": [],
        "migrations_failed": [f"unknown:{provider_id}"],
    }


def run_all_providers(conn) -> Dict[str, Any]:
    """Ejecuta todos los proveedores en orden; acumula resultados."""
    all_applied: List[str] = []
    all_failed: List[str] = []
    overall_ok = True
    messages: List[str] = []
    t_all = time.monotonic()
    logger.info(
        "legacy_mysql_schema: inicio run_all (%s proveedores)",
        len(PROVIDER_REGISTRY),
    )

    for p in PROVIDER_REGISTRY:
        t0 = time.monotonic()
        logger.info(
            "legacy_mysql_schema: inicio proveedor id=%s title=%s",
            p["id"],
            p.get("title"),
        )
        r = p["run"](conn)
        logger.info(
            "legacy_mysql_schema: fin proveedor id=%s success=%s duracion_s=%.2f",
            p["id"],
            r.get("success"),
            time.monotonic() - t0,
        )
        all_applied.extend(r.get("migrations_applied") or [])
        all_failed.extend(r.get("migrations_failed") or [])
        if r.get("message"):
            messages.append(f"[{p['id']}] {r['message']}")
        if not r.get("success", True):
            overall_ok = False

    logger.info(
        "legacy_mysql_schema: fin run_all duracion_total_s=%.2f",
        time.monotonic() - t_all,
    )
    return {
        "success": overall_ok and len(all_failed) == 0,
        "message": "\n".join(messages) if messages else mensaje_final(all_applied, all_failed),
        "migrations_applied": all_applied,
        "migrations_failed": all_failed,
    }
