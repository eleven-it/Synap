"""Asignaciones necesarias para que un cliente nuevo pueda recibir pedidos de su vendedor."""

from collections import Counter


class SinMarcasHabituales(ValueError):
    """El vendedor todavía no tiene marcas asignadas de las que se pueda heredar."""


def marcas_habituales_vendedor(cursor, cod_viajante: int) -> list[int]:
    """Marcas activas en la mayoría de su cartera; si no hay mayoría, las más frecuentes."""
    cursor.execute(
        """
        SELECT DISTINCT vcm.id_cliente, vcm.CodMarca
        FROM ecom_vendedor_cliente_marca vcm
        INNER JOIN cliente c ON c.Codigo = vcm.id_cliente AND c.Estado = 'Activo'
        INNER JOIN cliente_domicilio cd
            ON cd.id_cliente_domicilio = vcm.id_cliente_domicilio
            AND COALESCE(cd.anulado, 'No') = 'No'
        WHERE vcm.CodViajante = %s AND COALESCE(vcm.anulado, 'No') = 'No'
        """,
        [cod_viajante],
    )
    pares = {(int(cliente), int(marca)) for cliente, marca in cursor.fetchall()
             if cliente is not None and marca is not None}
    clientes = {cliente for cliente, _ in pares}
    if not clientes:
        raise SinMarcasHabituales(
            "El vendedor no tiene marcas activas en su cartera. Asignale una marca antes de crear clientes."
        )
    frecuencias = Counter(marca for _, marca in pares)
    mayoria = sorted(marca for marca, total in frecuencias.items() if total * 2 > len(clientes))
    if mayoria:
        return mayoria
    maximo = max(frecuencias.values())
    return sorted(marca for marca, total in frecuencias.items() if total == maximo)


def marcas_cliente_vendedor(cursor, cod_viajante: int, id_cliente: int) -> list[int]:
    """Para una sucursal nueva se copian las marcas vigentes de ese mismo cliente."""
    cursor.execute(
        """
        SELECT DISTINCT vcm.CodMarca FROM ecom_vendedor_cliente_marca vcm
        INNER JOIN cliente_domicilio cd
            ON cd.id_cliente_domicilio = vcm.id_cliente_domicilio
            AND COALESCE(cd.anulado, 'No') = 'No'
        WHERE vcm.CodViajante = %s AND vcm.id_cliente = %s
          AND COALESCE(vcm.anulado, 'No') = 'No'
        ORDER BY vcm.CodMarca
        """,
        [cod_viajante, id_cliente],
    )
    return [int(row[0]) for row in cursor.fetchall() if row and row[0] is not None]


def marcas_generales_vendedor(cursor, cod_viajante: int) -> list[int]:
    """Respaldo para vendedores nuevos con marcas asignadas en la tabla general."""
    cursor.execute(
        """
        SELECT DISTINCT vma.id_marca
        FROM vendedores_marcas_asignacion vma
        INNER JOIN marca m ON m.CodMarca = vma.id_marca
        WHERE vma.id_vendedor = %s AND COALESCE(m.anulado, 'No') = 'No'
        ORDER BY vma.id_marca
        """,
        [cod_viajante],
    )
    return [int(row[0]) for row in cursor.fetchall() if row and row[0] is not None]


def asignar_marcas_domicilio(cursor, cod_viajante: int, id_cliente: int,
                             id_domicilio: int, marcas: list[int], usuario_mod: str) -> None:
    if not marcas:
        raise SinMarcasHabituales("No hay marcas habilitadas para este vendedor y cliente.")
    for marca in marcas:
        cursor.execute(
            """
            INSERT INTO ecom_vendedor_cliente_marca
                (CodViajante, id_cliente, id_cliente_domicilio, CodMarca, anulado, usuario_mod)
            VALUES (%s, %s, %s, %s, 'No', %s)
            """,
            [cod_viajante, id_cliente, id_domicilio, marca, usuario_mod[:60]],
        )
