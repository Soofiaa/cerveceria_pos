"""Mi POS - Una intencion de la persona = un identificador (QA fase 2, B2).

Cada dialogo que mueve plata o stock crea una Intencion. Mientras no haya una respuesta clara de
la Caja 1, tocar el boton otra vez reenvia el MISMO identificador y la Caja 1 no lo aplica dos
veces. Otra operacion, aunque sea por el mismo monto, es otra Intencion. En la Caja 1 local no
hay red de por medio y el identificador no se usa.
"""

import uuid

from core import registro_errores
from flet_app.api_client import (ApiError, ReintentoInseguro, RespuestaPerdida, SinConexion, con_intencion)

# Con estos estados la Caja 1 no llego a mirar la operacion: no aclaran que paso con el envio anterior.
_NO_ACLARAN = (401, 403)


class Intencion:
    def __init__(self):
        self.renovar()

    def renovar(self):
        """Lo que venga ahora es otra operacion."""
        self.id = uuid.uuid4().hex
        self.dudosa = False         # se envio y no se supo que paso
        self.pudo_quedar = False    # hubo un envio dudoso: al cerrar conviene recargar lo que se ve
        self.caja1_antigua = False  # ese envio fue a una Caja 1 que no reconoce identificadores

    def ejecutar(self, fn, *args, **kwargs):
        """Llama a un metodo del backend (una sola peticion) con este identificador."""
        try:
            with con_intencion(self):
                res = fn(*args, **kwargs)
        except RespuestaPerdida:
            self.dudosa = self.pudo_quedar = True
            raise
        except ApiError as exc:
            if exc.status not in _NO_ACLARAN and not isinstance(exc, ReintentoInseguro):
                self.dudosa = False  # la Caja 1 reviso el identificador y contesto
            raise
        self.dudosa = False
        return res

    def mensaje(self, exc, hecho, no_hecho):
        """Texto honesto para la pantalla. hecho: «el abono quedó registrado»; no_hecho: «el abono no se registró»."""
        if isinstance(exc, RespuestaPerdida):
            inicio = f"No se supo si {hecho}: la Caja 1 no alcanzó a responder. "
            if self.caja1_antigua:
                return inicio + "Revisa en la Caja 1 antes de repetirlo."
            return inicio + ("Puedes reintentar aquí mismo: si ya quedó, no se repite. "
                             "Si prefieres cerrar, revisa antes en la Caja 1.")
        if isinstance(exc, SinConexion):
            if self.dudosa:
                return (f"Sin conexión con la Caja 1: todavía no se supo si {hecho}. Cuando vuelva, reintenta "
                        "aquí mismo: si ya quedó, no se repite.")
            return f"Sin conexión con la Caja 1: {no_hecho}."
        if not isinstance(exc, (ValueError, PermissionError, ApiError)):  # esos son respuestas normales, no fallas
            registro_errores.registrar(f"No se supo o falló: {no_hecho}", exc)
        texto = getattr(exc, "mensaje", None) or str(exc)
        if self.dudosa and not isinstance(exc, ReintentoInseguro):
            texto += f" Además, no se supo si {hecho}: revisa en la Caja 1."
        return texto


def es_conflicto(exc):
    """La operacion anterior SI quedo, con otros datos: lo escrito ahora no se aplico."""
    return getattr(exc, "codigo", None) == "operacion_conflicto"
