"""Cantidad física de renglones legacy, independiente de importes y documentos."""
from __future__ import annotations

from .resumen_v45 import _table_exists


def cantidad_habilitada(cursor) -> bool:
    if any(not _table_exists(cursor, table) for table in
           ("configuracion", "unidmed", "articulo", "stock")):
        return False
    cursor.execute(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema=DATABASE() AND "
        "((table_name='stock' AND column_name='unidad_art_peso') OR "
        "(table_name='articulo' AND column_name IN "
        "('cantidad_promedio_bulto','id_unimed')) OR "
        "(table_name='unidmed' AND column_name IN "
        "('id_unimed','descrip_corta','nombre_unimed')) OR "
        "(table_name='configuracion' AND column_name='usa_multiplica_bulto_promedio'))"
    )
    if int((cursor.fetchone() or (0,))[0] or 0) != 7:
        return False
    cursor.execute(
        "SELECT COALESCE(MAX(CASE WHEN "
        "UPPER(TRIM(COALESCE(usa_multiplica_bulto_promedio,'No')))='SI' "
        "THEN 1 ELSE 0 END),0) FROM configuracion"
    )
    return int((cursor.fetchone() or (0,))[0] or 0) > 0


def validar_modo(modo: str, habilitado: bool) -> None:
    if modo not in {"unidad", "peso"}:
        raise ValueError("Modo de cantidad inválido")
    if modo == "peso" and not habilitado:
        raise ValueError("La vista Unidad/Peso no está habilitada para esta empresa")


def expresion_cantidad(modo: str, habilitado: bool, *, stock="s", articulo="a",
                       unidad="um", absoluta=True) -> str:
    """Requiere JOIN a articulo/unidmed si habilitado; %% escapa el driver MySQL."""
    cantidad = f"COALESCE({stock}.Cantidad,0)"
    sign = f"CASE WHEN {stock}.TipoComp='Devol - Cliente' THEN -1 ELSE 1 END"
    if not habilitado:
        return f"ABS({cantidad})" if absoluta else f"({sign})*ABS({cantidad})"
    unit = (f"UPPER(COALESCE(NULLIF(TRIM({unidad}.descrip_corta),''),"
            f"NULLIF(TRIM({unidad}.nombre_unimed),''),'Unidad'))")
    weighted = f"({unit} LIKE 'KG%%' OR {unit} LIKE '%%KILO%%' OR {unit} LIKE '%%PESO%%')"
    if modo == "peso":
        expr = (f"CASE WHEN {weighted} THEN ABS({cantidad}) ELSE "
                f"ABS({cantidad})*GREATEST(COALESCE({articulo}.cantidad_promedio_bulto,0),0) END")
    else:
        expr = (f"CASE WHEN {weighted} THEN ABS(COALESCE({stock}.unidad_art_peso,0)) "
                f"ELSE ABS({cantidad}) END")
    if absoluta:
        return expr
    return f"({sign})*({expr})"
