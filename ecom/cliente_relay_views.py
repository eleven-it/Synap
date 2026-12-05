"""
Relays clientes mayoristapp (``relay-clientes.php``).
"""

from __future__ import annotations

from typing import Any, Dict

from django.urls import reverse
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from ecom.permissions import EcomMayoristappSessionPermission, _user_has_perm
from ecom.services.cliente_contacto_relay import alta_contacto_relay, lista_contactos_cliente
from ecom.services.cliente_domicilio_relay import (
    alta_domicilio_relay,
    edita_domicilio_relay,
    id_cliente_de_domicilio,
    trae_domicilio_completo,
    trae_opciones_visita,
)
from ecom.services.cliente_geo_relay import (
    list_departamentos,
    list_distritos,
    list_provincias,
    list_zonas_erp,
)
from ecom.services.cliente_rapido_escritura import (
    actualizar_cliente_rapido_json,
    alta_cliente_rapido,
    edita_cliente_rapido,
)
from ecom.services.cliente_rapido_relay import (
    inicio_payload,
    obtiene_cliente_fila,
    tipo_cliente_dict,
    tipo_iva_dict,
)
from ecom.services.cliente_relay import (
    MAYORISTAPP_FORMULARIO_COMPROBANTE,
    buscar_clientes_relay,
    cliente_accesible_por_sesion,
    resolver_url_formulario_comprobante,
)
from ecom.services.cliente_seleccion_relay import construir_payload_cliente_seleccionado
from ecom.services.cliente_transporte import consultar_transportes_cliente, fijar_transporte_cliente
from ecom.services.mayoristapp_session import (
    guardar_cliente_rapido_lista_sesion,
    guardar_cliente_seleccion_mayoristapp,
    guardar_formulario_comprobante_mayoristapp,
    leer_cliente_seleccionado,
    leer_idcliente_mayoristapp,
)
from ecom.services.mayoristapp_sesion_contexto import asegurar_contexto_mayoristapp
from ecom.services.precio_relays import lista_precio_relay_json
from ecom.services.vendedor_operativo import resolver_viajante_operativo
from core.utils.administranet_types import to_int_or_none


def _session_base_empresa(request: Request) -> str | None:
    data = (getattr(request, "session", None) or {}).get("user") or {}
    be = data.get("base_empresa")
    return str(be).strip() if be else None


def _session_user(request: Request) -> dict:
    return asegurar_contexto_mayoristapp(request)


def _cod_lista_desde_cliente_datos(cliente_datos: Dict[str, Any]) -> int | None:
    cod = to_int_or_none(cliente_datos.get("codListaPrecio"))
    if cod is not None:
        return cod
    lp = str(cliente_datos.get("listaPrecio") or "").strip().lower().replace("lista", "").strip()
    return to_int_or_none(lp)


def _payload_lista_precio_cliente(base: str, cliente_datos: Dict[str, Any]) -> Dict[str, Any]:
    """REQ-CAT-006: código, nombre legible y flag solo lectura."""
    cod = _cod_lista_desde_cliente_datos(cliente_datos)
    nombre = str(cliente_datos.get("listaPrecio") or "").strip()
    if cod is not None:
        for lst in lista_precio_relay_json(base, cod_lista_precio_cliente=cod):
            if to_int_or_none(lst.get("id")) == cod:
                nombre = str(lst.get("name") or nombre).strip() or nombre
                break
    return {
        "codigo": cod,
        "nombre": nombre or (f"Lista {cod}" if cod is not None else ""),
        "solo_lectura": True,
    }


def _url_pdf_lista_precio(request: Request) -> str:
    return request.build_absolute_uri(reverse("ecom:mayoristapp_lista_precios_pdf"))


class ClienteBuscarRelayAPIView(APIView):
    """
    GET/POST ``/ecom/api/mayoristapp/clientes/buscar/?ajax=1``

    Paridad POST ``buscarCliente`` (``queCliente``, ``claseBusqueda``, ``codigo``).
    GET: ``modoBus`` / ``modo_busqueda``, ``patron`` / ``queCliente``, ``codigo``, ``limit``.
    """

    permission_classes = [EcomMayoristappSessionPermission]

    def _parse(self, request: Request) -> tuple[str, str, str, int]:
        if request.method == "GET":
            modo = request.query_params.get("modoBus") or request.query_params.get("modo_busqueda") or ""
            patron = (
                request.query_params.get("patron")
                or request.query_params.get("queCliente")
                or request.query_params.get("q")
                or ""
            )
            codigo = request.query_params.get("codigo") or ""
            lim = to_int_or_none(request.query_params.get("limit")) or 10
        else:
            data = request.data
            modo = data.get("claseBusqueda") or data.get("modoBus") or ""
            patron = (data.get("queCliente") or data.get("patron") or "") or ""
            codigo = (data.get("codigo") or "") or ""
            lim = to_int_or_none(data.get("limit")) or 10
        return str(modo).strip().lower(), str(patron), str(codigo), max(1, min(int(lim), 50))

    def get(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if "ajax" not in request.query_params:
            return Response(
                {"detail": "Parámetro ajax requerido (paridad relay-clientes.php)."},
                status=400,
            )
        modo, patron, codigo, lim = self._parse(request)
        return self._ejecutar_busqueda(request, base, modo, patron, codigo, lim)

    def post(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if str(request.data.get("buscarCliente")) != "1":
            return Response(
                {"detail": "Parámetro buscarCliente=1 requerido en el cuerpo (paridad relay-clientes.php)."},
                status=400,
            )
        modo, patron, codigo, lim = self._parse(request)
        return self._ejecutar_busqueda(request, base, modo, patron, codigo, lim)

    @staticmethod
    def _filas_a_results_synap(rows: list) -> list[dict]:
        """Formato autocomplete Synap (`{ id, text }`) para tags_filter / presupuesto."""
        results = []
        for row in rows:
            cod = row.get("Codigo")
            if cod is None:
                cod = row.get("codigo")
            if cod is None:
                continue
            nombre = (row.get("nombre_cliente") or row.get("nombre") or row.get("Nombre") or "").strip()
            try:
                cid = int(cod)
            except (TypeError, ValueError):
                try:
                    cid = int(float(cod))
                except (TypeError, ValueError):
                    continue
            results.append({"id": cid, "text": nombre or str(cid)})
        return results

    def _ejecutar_busqueda(
        self, request: Request, base: str, modo: str, patron: str, codigo: str, lim: int
    ) -> Response:
        if not modo and (patron or codigo):
            modo = "codigo" if codigo and not patron else "texto"
        sess_user = _session_user(request)
        rows, err = buscar_clientes_relay(
            base,
            modo_busqueda=modo,
            patron_texto=patron,
            codigo_cliente=codigo,
            sess_user=sess_user,
            limit=lim,
            solo_cartera=str(request.query_params.get("cartera") or "") == "1",
        )
        msg_map = {
            "ingrese_busqueda": ("Debe ingresar una búsqueda.", 400),
            "codigo_invalido": ("Código de cliente inválido.", 400),
            "patron_vacio": ("Patrón de búsqueda vacío.", 400),
            "modo_invalido": ("modoBus / claseBusqueda debe ser codigo o texto.", 400),
        }
        if err:
            msg, status = msg_map.get(err, ("Error en búsqueda.", 400))
            return Response({"detail": msg, "codigo": err}, status=status)

        return Response(
            {
                "clientes": rows,
                "total": len(rows),
                "results": self._filas_a_results_synap(rows),
            }
        )


class ClienteSeleccionadoRelayAPIView(APIView):
    """
    GET ``/ecom/api/mayoristapp/clientes/seleccionado/?ajax=1``

    Paridad ``traeDatosClienteSeleccionado`` (JSON desde sesión).
    """

    permission_classes = [EcomMayoristappSessionPermission]

    def get(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)

        if "ajax" not in request.query_params:
            return Response(
                {"detail": "Parámetro ajax requerido (paridad relay-clientes.php)."},
                status=400,
            )

        data = leer_cliente_seleccionado(request)
        if data is None:
            return Response({})
        if isinstance(data, dict):
            return Response(data)
        return Response({"cliente": data})


class ClienteTransporteAPIView(APIView):
    """Consulta y fija el transporte predeterminado por domicilio de un cliente accesible."""

    permission_classes = [EcomMayoristappSessionPermission]

    def _cliente(self, request: Request):
        base = _session_base_empresa(request)
        codigo = to_int_or_none(
            request.query_params.get("codigo") if request.method == "GET" else request.data.get("codigo")
        )
        sess = _session_user(request)
        if not base or codigo is None or not cliente_accesible_por_sesion(base, codigo, sess, solo_cartera=True):
            return None, None, sess
        return base, codigo, sess

    def get(self, request: Request) -> Response:
        base, codigo, _sess = self._cliente(request)
        if base is None:
            return Response({"detail": "Cliente no disponible."}, status=403)
        return Response(consultar_transportes_cliente(base, codigo))

    def post(self, request: Request) -> Response:
        base, codigo, sess = self._cliente(request)
        if base is None or str(sess.get("tipousuario") or "").strip().lower() == "cliente":
            return Response({"detail": "Cliente no disponible."}, status=403)
        domicilio = to_int_or_none(request.data.get("id_domicilio"))
        transporte = to_int_or_none(request.data.get("id_transporte"))
        if domicilio is None or transporte is None:
            return Response({"detail": "Domicilio y transporte requeridos."}, status=400)
        if not fijar_transporte_cliente(base, codigo, domicilio, transporte):
            return Response({"detail": "Domicilio o transporte no disponible."}, status=400)
        return Response({"ok": True, **consultar_transportes_cliente(base, codigo)})


class ClienteComprobanteFormularioRelayAPIView(APIView):
    """
    GET ``/ecom/api/mayoristapp/clientes/comprobante-formulario/?ajax=1&frm=<0-5>``

    Paridad ``seleccionarComprobante`` (guarda en sesión y devuelve JSON con URL).
    """

    permission_classes = [EcomMayoristappSessionPermission]

    def get(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)

        if "ajax" not in request.query_params:
            return Response(
                {"detail": "Parámetro ajax requerido (paridad relay-clientes.php)."},
                status=400,
            )

        frm = to_int_or_none(request.query_params.get("frm"))
        if frm is None or frm not in MAYORISTAPP_FORMULARIO_COMPROBANTE:
            return Response({"detail": "frm debe ser un entero entre 0 y 5."}, status=400)

        formulario, url = MAYORISTAPP_FORMULARIO_COMPROBANTE[frm]
        url = resolver_url_formulario_comprobante(url, request)
        try:
            guardar_formulario_comprobante_mayoristapp(request, formulario, url)
        except Exception:
            return Response({"detail": "No se pudo guardar el formulario en sesión."}, status=500)

        return Response({"estado": "ok", "url": url, "formulario": formulario})


class ClienteSeleccionarRelayAPIView(APIView):
    """
    POST ``/ecom/api/mayoristapp/clientes/seleccionar/?ajax=1``

    Paridad ``selecciona_cliente`` en ``relay-cliente-rapido.php`` (cuerpo JSON ``codigo`` / ``codCliente``).
    """

    permission_classes = [EcomMayoristappSessionPermission]

    def post(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if "ajax" not in request.query_params:
            return Response(
                {"detail": "Parámetro ajax requerido (paridad relay PHP)."},
                status=400,
            )
        cod = to_int_or_none(request.data.get("codigo") or request.data.get("codCliente"))
        if cod is None:
            return Response({"detail": "codigo o codCliente requerido."}, status=400)
        sess_user = _session_user(request)
        if not cliente_accesible_por_sesion(base, cod, sess_user):
            return Response({"detail": "Cliente no disponible o sin permiso."}, status=403)
        cv = resolver_viajante_operativo(sess_user)
        cliente_datos, autoriza, domicilios, iva_inc = construir_payload_cliente_seleccionado(base, cod, cv)
        if not cliente_datos:
            return Response({"detail": "No se encontró el cliente."}, status=404)
        guardar_cliente_seleccion_mayoristapp(
            request,
            cliente_datos=cliente_datos,
            autoriza_credito=autoriza,
            idcliente=cod,
            domicilios_cliente=domicilios,
            iva_incluido=iva_inc,
        )
        lista_payload = _payload_lista_precio_cliente(base, cliente_datos)
        return Response(
            {
                "estado": "ok",
                "idcliente": cod,
                "ivaIncluido": iva_inc,
                "listaPrecio": lista_payload,
                "lista_precio_pdf_url": _url_pdf_lista_precio(request),
            }
        )


class ClienteDomicilioRelayAPIView(APIView):
    """
    GET/POST ``/ecom/api/mayoristapp/clientes/domicilio/?ajax=1``

    Paridad ``relay-cliente-domicilio.php`` (acciones ``traer``, ``provincia``, ``departamento``, ``distrito``, ``zona``, ``alta``, ``editar``).
    """

    permission_classes = [EcomMayoristappSessionPermission]

    @staticmethod
    def _validar_domicilio(base, data, editar=False):
        sufijo = "Ed" if editar else ""
        calle = str(data.get(f"calleCliente{sufijo}") or "").strip()
        numero = str(data.get(f"numeroCliente{sufijo}") or "").strip()
        depto = str(data.get(f"deptoCliente{sufijo}") or "").strip()
        if not calle or not numero or len(calle) > 160 or len(numero) > 30 or len(depto) > 80:
            return "Completá el nombre o calle y el código o número de sucursal."
        provincia = to_int_or_none(data.get(f"provinciaCliente{sufijo}"))
        departamento = to_int_or_none(data.get(f"departamentoCliente{sufijo}"))
        distrito = to_int_or_none(data.get(f"distritoCliente{sufijo}"))
        zona = to_int_or_none(data.get(f"zonaCliente{sufijo}"))
        transporte = to_int_or_none(data.get(f"idTransporte{sufijo}"))
        if provincia not in list_provincias(base):
            return "Seleccioná una provincia válida."
        if departamento not in list_departamentos(base, provincia):
            return "Seleccioná un departamento de esa provincia."
        if distrito not in list_distritos(base, departamento):
            return "Seleccioná una localidad de ese departamento."
        if zona is not None and zona not in list_zonas_erp(base, provincia):
            return "Seleccioná una zona de esa provincia."
        if transporte is not None:
            disponibles = consultar_transportes_cliente(base, to_int_or_none(data.get("idCliente")) or 0)["transportes"]
            if transporte not in {to_int_or_none(t["id"]) for t in disponibles}:
                return "Seleccioná un transporte activo."
        return None

    @staticmethod
    def _refrescar_sesion(request, base, codigo, sess_user):
        if to_int_or_none(leer_idcliente_mayoristapp(request)) != codigo:
            return
        cv = resolver_viajante_operativo(sess_user)
        cliente, _, domicilios, _ = construir_payload_cliente_seleccionado(base, codigo, cv)
        if cliente:
            bag = request.session.get("mayoristapp") or {}
            bag["domicilios_cliente"] = domicilios
            request.session["mayoristapp"] = bag
            request.session["domicilios_cliente"] = domicilios
            request.session.modified = True

    def get(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if "ajax" not in request.query_params:
            return Response({"detail": "Parámetro ajax requerido."}, status=400)
        accion = (request.query_params.get("accion") or "").strip().lower()
        sess_user = _session_user(request)
        id_pais = to_int_or_none(request.query_params.get("idPais"))
        id_prov = to_int_or_none(request.query_params.get("idProvincia"))
        id_dep = to_int_or_none(request.query_params.get("idDepartamento"))
        id_dist = to_int_or_none(request.query_params.get("idDistrito"))

        if accion == "traer":
            id_dom = to_int_or_none(request.query_params.get("idDomicilio"))
            if id_dom is None:
                return Response({"detail": "idDomicilio requerido."}, status=400)
            id_cli = id_cliente_de_domicilio(base, id_dom)
            if id_cli is None or not cliente_accesible_por_sesion(base, id_cli, sess_user, solo_cartera=True):
                return Response({"detail": "Domicilio no disponible."}, status=403)
            dm, err = trae_domicilio_completo(base, id_dom)
            if err or not dm:
                return Response({"detail": "No se encontró el domicilio."}, status=404)
            cp = dm.get("CodProvincia")
            prov = list_provincias(base, id_pais)
            dep = list_departamentos(base, cp)
            dist = list_distritos(base, dm.get("IDDepartamento"))
            zona = list_zonas_erp(base, cp)
            return Response({"dom": dm, "prov": prov, "dep": dep, "dist": dist, "zona": zona})

        if accion == "provincia":
            return Response(list_provincias(base, id_pais))
        if accion == "departamento":
            return Response(list_departamentos(base, id_prov))
        if accion == "distrito":
            return Response(list_distritos(base, id_dep))
        if accion == "zona":
            return Response(list_zonas_erp(base, id_prov))
        return Response({"detail": "accion inválida (use traer, provincia, departamento, distrito, zona)."}, status=400)

    def post(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if "ajax" not in request.query_params:
            return Response({"detail": "Parámetro ajax requerido."}, status=400)
        accion = (request.data.get("accion") or "").strip().lower()
        sess_user = _session_user(request)
        if str(sess_user.get("tipousuario") or "").strip().lower() == "cliente":
            return Response({"detail": "Sin permiso para gestionar domicilios."}, status=403)
        if accion == "alta":
            if not (_user_has_perm(request, "clientes.crear") or _user_has_perm(request, "clientes.editar")
                    or _user_has_perm(request, "ecom.clientes.editar")):
                return Response({"detail": "Sin permiso para agregar domicilios."}, status=403)
            id_cli = to_int_or_none(request.data.get("idCliente"))
            if id_cli is None or not cliente_accesible_por_sesion(base, id_cli, sess_user, solo_cartera=True):
                return Response({"detail": "Cliente no disponible para alta de domicilio."}, status=403)
            error = self._validar_domicilio(base, request.data)
            if error:
                return Response({"detail": error}, status=400)
            payload, err = alta_domicilio_relay(
                base, dict(request.data),
                cod_viajante=resolver_viajante_operativo(sess_user),
                usuario_mod=str(sess_user.get("cod_usuario") or sess_user.get("nombre_usuario") or "-"),
            )
            if err:
                return Response({"detail": err, "estado": "error"}, status=400)
            self._refrescar_sesion(request, base, id_cli, sess_user)
            return Response(payload)
        if accion == "editar":
            if not (_user_has_perm(request, "clientes.editar") or _user_has_perm(request, "ecom.clientes.editar")):
                return Response({"detail": "Sin permiso para editar domicilios."}, status=403)
            id_dom = to_int_or_none(request.data.get("idClienteDom"))
            if id_dom is None:
                return Response({"detail": "idClienteDom requerido."}, status=400)
            id_cli = id_cliente_de_domicilio(base, id_dom)
            if id_cli is None or not cliente_accesible_por_sesion(base, id_cli, sess_user, solo_cartera=True):
                return Response({"detail": "Domicilio no disponible."}, status=403)
            error = self._validar_domicilio(base, request.data, editar=True)
            if error:
                return Response({"detail": error}, status=400)
            payload, err = edita_domicilio_relay(base, dict(request.data))
            if err:
                return Response({"detail": err, "estado": "error"}, status=400)
            self._refrescar_sesion(request, base, id_cli, sess_user)
            return Response(payload)
        return Response({"detail": "accion inválida (use alta o editar)."}, status=400)


class ClienteDomicilioOpcionesVisitaRelayAPIView(APIView):
    """
    GET ``/ecom/api/mayoristapp/clientes/domicilio-opciones-visita/?traeVisita=1&tipoVisita=…``

    Paridad ``traeVisita`` en ``relay-cliente-domicilio.php``.
    """

    permission_classes = [EcomMayoristappSessionPermission]

    def get(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if str(request.query_params.get("traeVisita")) != "1":
            return Response({"detail": "traeVisita=1 requerido."}, status=400)
        tv = request.query_params.get("tipoVisita") or ""
        return Response(trae_opciones_visita(str(tv)))


class ClienteContactoRelayAPIView(APIView):
    """
    GET/POST ``/ecom/api/mayoristapp/clientes/contacto/?ajax=1``

    Paridad ``relay-contacto-cliente.php`` (respuesta JSON en lugar de HTML).
    """

    permission_classes = [EcomMayoristappSessionPermission]

    def get(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if "ajax" not in request.query_params:
            return Response({"detail": "Parámetro ajax requerido."}, status=400)
        accion = (request.query_params.get("accion") or "lista").strip().lower()
        if accion != "lista":
            return Response({"detail": "GET solo soporta accion=lista."}, status=400)
        id_cli = leer_idcliente_mayoristapp(request)
        if id_cli is None:
            return Response({"detail": "No hay idcliente en sesión."}, status=400)
        sess_user = _session_user(request)
        if not cliente_accesible_por_sesion(base, id_cli, sess_user):
            return Response({"detail": "Cliente no disponible."}, status=403)
        rows = lista_contactos_cliente(base, id_cli)
        return Response({"contactos": rows, "total": len(rows)})

    def post(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if "ajax" not in request.query_params:
            return Response({"detail": "Parámetro ajax requerido."}, status=400)
        accion = (request.data.get("accion") or "").strip().lower()
        if accion != "alta":
            return Response({"detail": "accion=alta requerido."}, status=400)
        id_cli = leer_idcliente_mayoristapp(request)
        if id_cli is None:
            return Response({"detail": "No hay idcliente en sesión."}, status=400)
        sess_user = _session_user(request)
        if not cliente_accesible_por_sesion(base, id_cli, sess_user):
            return Response({"detail": "Cliente no disponible."}, status=403)
        completo = str(sess_user.get("contacto_completo") or "No")
        ok, err = alta_contacto_relay(
            base,
            id_cliente=id_cli,
            completo=completo,
            nombre_contacto=str(request.data.get("nombreContacto") or ""),
            tipo_doc=str(request.data.get("tipoDocContacto") or ""),
            nro_doc=str(request.data.get("nroDocContacto") or ""),
            telefono_contacto=str(request.data.get("telefonoContacto") or ""),
            email_contacto=str(request.data.get("emailContacto") or ""),
        )
        if not ok:
            return Response({"detail": err or "Error al alta contacto.", "estado": "error"}, status=400)
        rows = lista_contactos_cliente(base, id_cli)
        return Response({"estado": "ok", "contactos": rows, "total": len(rows)})


class ClienteRapidoRelayAPIView(APIView):
    """
    GET/POST ``/ecom/api/mayoristapp/clientes/rapido/?ajax=1&accion=…``

    GET: ``inicio``, ``tipoCliente``, ``ivaCliente``, ``provincia``, ``departamento``, ``distrito``, ``obtieneCliente``.

    POST: ``altaCliente`` / ``editaCliente`` (paridad ``relay-cliente-rapido.php``).
    """

    permission_classes = [EcomMayoristappSessionPermission]

    def post(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if "ajax" not in request.query_params:
            return Response({"detail": "Parámetro ajax requerido."}, status=400)
        accion = (request.data.get("accion") or "").strip().lower()
        sess_user = _session_user(request)
        if accion in ("altacliente", "editacliente"):
            codigo_permiso = "clientes.crear" if accion == "altacliente" else "clientes.editar"
            if str(sess_user.get("tipousuario") or "").strip().lower() == "cliente" or not (
                _user_has_perm(request, codigo_permiso)
                or (accion == "editacliente" and _user_has_perm(request, "ecom.clientes.editar"))
            ):
                return Response({"detail": "Sin permiso para gestionar clientes."}, status=403)
        if accion == "altacliente":
            if str(request.data.get("tipoDocCliente") or "").upper() not in ("CUIT", "DNI"):
                return Response({"detail": "Tipo de documento inválido."}, status=400)
            obligatorios = {
                "nombreCliente": "nombre del cliente",
                "tipoDocCliente": "tipo de documento",
                "ivaCliente": "condición de IVA",
                "tipoCliente": "tipo de cliente",
                "calleCliente": "calle",
                "numeroCliente": "número de domicilio",
                "provinciaCliente": "provincia",
                "departamentoCliente": "departamento o partido",
                "distritoCliente": "localidad",
            }
            for clave, etiqueta in obligatorios.items():
                if not str(request.data.get(clave) or "").strip():
                    return Response({"detail": f"Ingresá {etiqueta}."}, status=400)
            clave_doc = "nroDocCliente" if str(request.data.get("tipoDocCliente")).upper() == "DNI" else "nroCuitCliente"
            if not str(request.data.get(clave_doc) or "").strip():
                return Response({"detail": "Ingresá el CUIT o DNI."}, status=400)
            resultado = alta_cliente_rapido(base, dict(request.data), sess_user)
            if isinstance(resultado, dict):
                return Response(resultado, status=400)
            cod = resultado
            cv = resolver_viajante_operativo(sess_user)
            cliente_datos, autoriza, domicilios, iva_inc = construir_payload_cliente_seleccionado(base, cod, cv)
            if cliente_datos:
                guardar_cliente_seleccion_mayoristapp(
                    request,
                    cliente_datos=cliente_datos,
                    autoriza_credito=autoriza,
                    idcliente=cod,
                    domicilios_cliente=domicilios,
                    iva_incluido=iva_inc,
                )
            lista_json = actualizar_cliente_rapido_json(base, sess_user)
            guardar_cliente_rapido_lista_sesion(request, lista_json)
            nombre = str(request.data.get("nombreCliente") or "").strip()
            return Response(
                {
                    "status": "ok",
                    "cartel": f"cliente {nombre} ingresado con exito",
                    "codigo": cod,
                }
            )

        if accion == "editacliente":
            cod_cli = to_int_or_none(request.data.get("codCliente"))
            if cod_cli is None:
                return Response({"detail": "codCliente requerido."}, status=400)
            if not cliente_accesible_por_sesion(base, cod_cli, sess_user):
                return Response({"detail": "Cliente no disponible."}, status=403)
            resultado = edita_cliente_rapido(base, dict(request.data), sess_user)
            if isinstance(resultado, dict):
                return Response(resultado, status=400)
            cod = int(resultado)
            cv = resolver_viajante_operativo(sess_user)
            cliente_datos, autoriza, domicilios, iva_inc = construir_payload_cliente_seleccionado(base, cod, cv)
            if cliente_datos:
                guardar_cliente_seleccion_mayoristapp(
                    request,
                    cliente_datos=cliente_datos,
                    autoriza_credito=autoriza,
                    idcliente=cod,
                    domicilios_cliente=domicilios,
                    iva_incluido=iva_inc,
                )
            return Response({"status": "ok", "cartel": "cliente editado con exito", "codigo": cod})

        return Response({"detail": "accion inválida (use altaCliente o editaCliente)."}, status=400)

    def get(self, request: Request) -> Response:
        base = _session_base_empresa(request)
        if not base:
            return Response({"detail": "No se encontró base_empresa en la sesión."}, status=400)
        if "ajax" not in request.query_params:
            return Response({"detail": "Parámetro ajax requerido."}, status=400)
        accion = (request.query_params.get("accion") or "").strip().lower()
        id_pais = to_int_or_none(request.query_params.get("idPais"))
        id_prov = to_int_or_none(request.query_params.get("idProvincia"))
        id_dep = to_int_or_none(request.query_params.get("idDepartamento"))
        sess_user = _session_user(request)

        if accion == "inicio":
            return Response(inicio_payload(base))
        if accion == "tipocliente":
            return Response(tipo_cliente_dict(base))
        if accion == "ivacliente":
            return Response(tipo_iva_dict(base))
        if accion == "provincia":
            return Response(list_provincias(base, id_pais))
        if accion == "departamento":
            return Response(list_departamentos(base, id_prov))
        if accion == "distrito":
            return Response(list_distritos(base, id_dep))
        if accion == "obtienecliente":
            cod = to_int_or_none(request.query_params.get("codCliente"))
            if cod is None:
                return Response({"detail": "codCliente requerido."}, status=400)
            if not cliente_accesible_por_sesion(base, cod, sess_user):
                return Response({"detail": "Cliente no disponible."}, status=403)
            fila = obtiene_cliente_fila(base, cod)
            if not fila:
                return Response({"detail": "No se encontró el cliente."}, status=404)
            return Response({"cliente": fila})
        return Response({"detail": "accion inválida."}, status=400)
