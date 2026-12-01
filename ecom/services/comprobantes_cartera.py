"""Listado combinado de comprobantes visibles en la cartera del vendedor."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.mysql_pool import mysql_cursor
from ecom.services.cliente_relay import _sesion_para_cartera
from ecom.services.vendedor_asignacion_sql import where_vendedor_cliente


TIPOS_CUENTA = ("FA", "FB", "FC", "FE", "FM", "NCA", "NCB", "NCC", "NCE", "NCM",
                "REC", "NDA", "NDB", "NDC", "NDE", "NDM")
GRUPOS = {
    "todos": (("PRE", "PED"), TIPOS_CUENTA),
    "presupuestos": (("PRE",), ()),
    "pedidos": (("PED",), ()),
    "facturas": ((), ("FA", "FB", "FC", "FE", "FM")),
    "notas-credito": ((), ("NCA", "NCB", "NCC", "NCE", "NCM")),
    "recibos": ((), ("REC",)),
    "notas-debito": ((), ("NDA", "NDB", "NDC", "NDE", "NDM")),
}


def _validar_fecha(value: str) -> str:
    if not value:
        return ""
    return date.fromisoformat(value).isoformat()


def listar_comprobantes_cartera(base: str, sesion: dict, filtros: dict, pagina: int = 1):
    """Devuelve una página de 50 documentos y un indicador de página siguiente."""
    grupo = str(filtros.get("tipo") or "todos").strip().lower()
    if grupo not in GRUPOS:
        raise ValueError("Tipo de comprobante inválido.")
    desde = _validar_fecha(str(filtros.get("desde") or "").strip())
    hasta = _validar_fecha(str(filtros.get("hasta") or "").strip())
    if desde and hasta and desde > hasta:
        raise ValueError("La fecha inicial debe ser anterior a la final.")
    cliente = str(filtros.get("cliente") or "").strip()[:80]
    numero = str(filtros.get("numero") or "").strip()[:60]
    pagina = max(1, min(int(pagina), 1000))
    alcance, p_alcance = where_vendedor_cliente(base, _sesion_para_cartera(sesion, True))
    partes, parametros = [], []
    for origen, tabla, tipos in (("comp_ped", "cp", GRUPOS[grupo][0]),
                                 ("cuentacliente", "cc", GRUPOS[grupo][1])):
        if not tipos:
            continue
        condiciones = [f"{tabla}.TipoComprobante IN ({','.join(['%s'] * len(tipos))})",
                      f"COALESCE({tabla}.Anulado, 'No') <> 'Si'",
                      "COALESCE(cliente.Estado, 'Activo') = 'Activo'"]
        valores = list(tipos)
        if desde:
            condiciones.append(f"{tabla}.Fecha >= %s")
            valores.append(desde)
        if hasta:
            condiciones.append(f"{tabla}.Fecha < DATE_ADD(%s, INTERVAL 1 DAY)")
            valores.append(hasta)
        if cliente:
            condiciones.append("(cliente.nombre_cliente LIKE %s OR CAST(cliente.Codigo AS CHAR) = %s)")
            valores.extend([f"%{cliente}%", cliente])
        if numero:
            condiciones.append(f"{tabla}.NroComprobante LIKE %s")
            valores.append(f"%{numero}%")
        valores.extend(p_alcance)
        if origen == "comp_ped":
            neto = "COALESCE(cp.SubtotalDesc, 0)"
            iva = "COALESCE(cp.IVA1, 0) + COALESCE(cp.IVA2, 0)"
            total = "COALESCE(cp.ImporteVenta, 0)"
        else:
            neto = "CASE WHEN cc.TipoComprobante = 'REC' THEN 0 ELSE COALESCE(cc.SubTotalDesc, 0) END"
            iva = "CASE WHEN cc.TipoComprobante = 'REC' THEN 0 ELSE COALESCE(cc.IVA1, 0) + COALESCE(cc.IVA2, 0) END"
            total = "CASE WHEN cc.TipoComprobante = 'REC' THEN COALESCE(cc.ImporteCobro, 0) " \
                    "WHEN LEFT(cc.TipoComprobante, 2) = 'NC' THEN COALESCE(NULLIF(cc.ImporteVenta, 0), cc.ImporteCobro, 0) " \
                    "ELSE COALESCE(cc.ImporteVenta, 0) END"
        partes.append(f"""
            SELECT '{origen}' AS origen, {tabla}.CodigoMovimiento AS referencia,
                   {tabla}.Codigo AS cliente_id, {tabla}.Fecha AS fecha,
                   {tabla}.NroComprobante AS numero, {tabla}.TipoComprobante AS tipo,
                   {neto} AS neto, {iva} AS iva, {total} AS total,
                   {tabla}.Estado AS estado, {tabla}.CondVenta AS condicion,
                   cliente.nombre_cliente AS cliente, COALESCE(v.Nombre, '') AS vendedor
            FROM {origen} AS {tabla}
            JOIN cliente ON cliente.Codigo = {tabla}.Codigo
            LEFT JOIN viajantes v ON v.CodViajante = {tabla}.CodViajante
            WHERE {' AND '.join(condiciones)} {alcance}
        """)
        parametros.extend(valores)
    sql = "SELECT * FROM (" + " UNION ALL ".join(partes) + ") docs ORDER BY fecha DESC, referencia DESC LIMIT %s OFFSET %s"
    parametros.extend([51, (pagina - 1) * 50])
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(sql, parametros)
        rows = list(cursor.fetchall() or [])
    filas = []
    for row in rows[:50]:
        item = dict(row)
        for key in ("neto", "iva", "total"):
            item[key] = Decimal(str(item.get(key) or 0))
        filas.append(item)
    return filas, len(rows) > 50


def obtener_referencia_comprobante(base: str, origen: str, referencia: int):
    """Resuelve un documento exacto; la autorización de cartera se verifica en la vista."""
    if origen not in ("comp_ped", "cuentacliente"):
        return None
    tipos = ("PRE", "PED") if origen == "comp_ped" else TIPOS_CUENTA
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(
            f"SELECT Codigo AS cliente_id, TipoComprobante AS tipo, "
            f"NroComprobante AS numero FROM {origen} "
            f"WHERE CodigoMovimiento = %s AND TipoComprobante IN "
            f"({','.join(['%s'] * len(tipos))}) "
            "AND COALESCE(Anulado, 'No') <> 'Si' LIMIT 1",
            [referencia, *tipos],
        )
        return cursor.fetchone()
