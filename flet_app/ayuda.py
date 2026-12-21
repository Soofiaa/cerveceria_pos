"""Ayuda dentro de la app: el manual completo, en lenguaje simple.

Botón «Ayuda» en la barra superior, visible para administrador y cajero.
Abre un diálogo con buscador y secciones navegables. No toca datos.
"""

import unicodedata

import flet as ft

# (título, texto). Pasos numerados, sin palabras técnicas.
SECCIONES = [
    ("Vender", """1. Abre el turno con el fondo de caja (la plata con la que partes).
2. Busca el producto por nombre o código, o pásalo por el lector. Toca para agregarlo a la cuenta.
3. Atajos: F2 busca, F4 cobra, Esc cierra.
4. Producto por peso: escribe los gramos, por ejemplo 350. También acepta kilos con coma: 0,350.
5. Producto común: para cobrar algo que no está creado, escribe el monto.
6. Si el código de barras no existe, la app ofrece crear el producto en el momento.
7. Cambiar usuario no te desconecta: si cancelas, sigues como estabas."""),
    ("Cobrar", """1. Toca Cobrar y elige cómo pagan: efectivo, tarjeta, transferencia, fiado o mixto.
2. En efectivo, el redondeo es el legal: de 1 a 5 baja, de 6 a 9 sube a la decena. Ejemplo: $1.911 se cobra $1.910 y $1.937 se cobra $1.940.
3. Pago mixto: escribe una parte y la otra se calcula sola.
4. Propina: si el local la usa, se activa en Configuración → Venta. Al cobrar sugiere 10% y se puede cambiar. No va con fiado.
5. Entrega el comprobante si lo piden."""),
    ("Descuentos", """1. Al cobrar puedes aplicar descuento al total: porcentaje o monto fijo.
2. El administrador lo aplica directo.
3. El cajero necesita el PIN de un administrador para autorizarlo.
4. El descuento nunca puede ser igual o mayor que el total."""),
    ("Devoluciones y anulaciones", """1. En Reportes busca la venta y toca Devolver o Anular. Solo administrador, con turno abierto.
2. Devolución parcial: elige qué productos y cuántos vuelven. La plata sale del turno actual.
3. «Vuelve al stock» viene marcado: desmárcalo si el producto no vuelve a la estantería.
4. Una venta con devoluciones ya no se puede anular completa.
5. Si la venta fue fiada, la devolución rebaja la deuda primero."""),
    ("Mesas", """1. Activa Atender mesas en Configuración → Venta.
2. Cada mesa tiene su cuenta. Toca la mesa para abrirla o seguir agregando.
3. Puedes mover las mesas en el diagrama para que se parezca a tu salón.
4. Dividir cuenta: por lo que consumió cada uno, o por monto entre varios pagadores.
5. Al cobrar, la mesa queda libre."""),
    ("Fiados", """1. Al cobrar, elige Fiado y el cliente. La deuda queda anotada.
2. En la pestaña Fiados ves quién debe y registras abonos parciales o totales.
3. Si tu local no fía, apaga Permitir fiados en Configuración → Venta. Los abonos siguen permitidos y las deudas no se borran."""),
    ("Productos e inventario", """1. En Productos creas y editas: nombre, precio, costo, código de barras, foto y stock mínimo.
2. Ver el inventario: en Productos ves el stock de cada uno; los que están bajos se marcan «Stock bajo».
3. Al entrar como administrador, Mi POS avisa si hay productos con stock bajo.
4. Lista de compras: en Reportes, muestra lo que queda poco y hay que comprar.
5. Etiquetas: en Productos, botón Etiquetas. Elige productos y plantilla, y se genera un PDF para imprimir.
6. Si no llevas inventario, apágalo en Configuración → Venta. Tus datos no se borran."""),
    ("Inventario en el teléfono", """1. En Productos toca el botón del QR y escanea el código con el teléfono.
2. El teléfono muestra el inventario de la caja principal, con su clave propia.
3. Solo se actualiza mientras la caja principal esté encendida, con la app abierta y en la misma red WiFi.
4. Si no hay conexión, el teléfono avisa y puede mostrar la última copia guardada."""),
    ("Compras, kardex y mermas", """1. En Compras registras lo que entra: productos, cantidades y costo. El costo promedio se actualiza solo.
2. Kardex: el historial de movimientos de cada producto (compras, ventas, ajustes, mermas).
3. Merma: cuando algo se pierde o se echa a perder, anótalo con el motivo. No deja el stock negativo.
4. Una compra se puede anular si el stock alcanza. Solo administrador."""),
    ("Envases retornables", """1. En Configuración → Venta crea los tipos de envase y su depósito, por ejemplo botella $300.
2. Al vender un producto con envase: si el cliente trae el envase, no se cobra depósito; si no lo trae, se suma.
3. Cuando devuelve el envase solo, se le entrega el depósito en efectivo o como descuento de la cuenta.
4. El depósito no es venta: no suma a la ganancia."""),
    ("Packs y productos compuestos", """1. Un pack junta productos que ya existen, con su propio precio. Ejemplo: pack de 2 unidades + 350 gramos de otro.
2. El pack no tiene stock propio: se vende si alcanzan los componentes, y al vender bajan ellos.
3. Un pack no puede contener otro pack.
4. Se cobra como un producto normal: descuento, fiado, mesas y dividir funcionan igual."""),
    ("Cierre del turno", """1. Toca Cerrar turno.
2. Cuenta el efectivo y escribe cuánto hay. Mi POS no te muestra lo esperado antes, para que el conteo sea honesto.
3. Al cerrar ves esperado, contado y diferencia. La tarjeta va aparte.
4. Entradas y salidas de plata que no son ventas se anotan con Movimiento de caja, con su motivo."""),
    ("Reportes", """Ventas, ganancia, margen, productos más vendidos, propinas e historial de turnos.
Solo el administrador los ve.
Puedes exportar a CSV para Excel o a PDF.
El historial de turnos muestra cada cierre con su diferencia; un turno abierto no muestra lo esperado."""),
    ("Respaldos", """Mi POS respalda solo, todos los días.
En Configuración → Licencia → Respaldos puedes restaurar un respaldo anterior.
Solo administrador, en la caja principal y con el turno cerrado.
Al restaurar, la app queda en solo lectura hasta que la cierres y la abras de nuevo."""),
    ("Varias cajas", """La primera caja es la principal y guarda los datos. Las demás son computadores que se conectan a ella por la red del local.
1. En la principal: Configuración → Cajas → «La caja principal». Ahí ves la dirección y la clave de conexión.
2. En cada caja adicional: Configuración → Cajas → «Una caja adicional», y escribe esa dirección y clave.
3. Cada caja tiene su propio turno.
4. Si la principal se apaga, las demás muestran «sin conexión» y esperan: no venden por su cuenta.
5. La licencia dice cuántas cajas permite el local."""),
    ("Licencia", """En Configuración → Licencia puedes pegar el código que te enviaron o cargar el archivo de licencia.
La app verifica si es válida y te dice de qué tipo es antes de guardarla.
Si vence: primero avisa, después da días de gracia y al final abre en solo lectura. Tus datos siguen ahí y se pueden ver y exportar."""),
    ("Configuración", """Negocio: nombre del local, RUT, dirección, teléfono, logo, tipo de negocio y tema de colores.
Venta: mesas, fiados, inventario, envases y propina.
Cajas: qué caja es esta, claves de conexión e inventario en el teléfono.
Impresora: impresora de boletas, ancho de papel y correo de comprobantes.
Licencia: tu licencia, cajas permitidas y respaldos.
Boleta: boleta electrónica, si tu local la contrató.
Toca Guardar al final; el botón queda visible en todas las pestañas."""),
    ("Impresora y comprobantes", """En Configuración → Impresora elige la impresora de boletas y el ancho del papel (58 u 80 mm).
Puedes enviar el comprobante por correo si configuras el correo de salida.
Si no imprime: revisa que la impresora esté encendida, con papel y sea la elegida en Configuración."""),
    ("Boleta electrónica (opcional)", """Es opcional: solo si tu local contrata el servicio.
Se configura en Configuración → Boleta con la clave de tu proveedor.
Mientras esté en «Solo pruebas», las boletas no valen ante el SII.
Nunca compartas tu certificado digital ni su clave con nadie."""),
    ("Usuarios y permisos", """Cajero: vende y ve productos.
Administrador: además configura, ve reportes y ganancia, anula ventas y autoriza descuentos.
El PIN es de 4 a 6 números y es la clave de cada persona para entrar. No se comparte.
Si un cajero olvida su PIN, el administrador se lo cambia en Usuarios."""),
    ("Si algo sale mal", """«Sin conexión» en una caja adicional: la caja principal debe estar encendida, con la app abierta y en la misma red WiFi.
No puedo cobrar: ¿abriste el turno? Sin turno abierto no se cobra.
La app abre en solo lectura: la licencia venció o no es válida. Carga una vigente en Configuración → Licencia.
No imprime: impresora encendida, con papel y elegida en Configuración → Impresora.
El teléfono no actualiza el inventario: la caja principal debe estar encendida con la app abierta.
Olvidé el PIN de un cajero: el administrador lo cambia en Usuarios."""),
]


def _normalizar(texto):
    """Minúsculas sin tildes, para buscar «fiado» y encontrar «Fiados»."""
    sin_tildes = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in sin_tildes if not unicodedata.combining(c)).lower()


def buscar_secciones(consulta):
    """Secciones cuyo título o texto contiene la consulta (sin tildes)."""
    q = _normalizar(consulta).strip()
    if not q:
        return list(SECCIONES)
    return [(t, x) for t, x in SECCIONES if q in _normalizar(t) or q in _normalizar(x)]


def abrir_ayuda(page, colors):
    """Diálogo de ayuda con buscador y secciones. Para admin y cajero."""
    dlg = ft.AlertDialog(modal=False, bgcolor=colors["surface"])
    titulo = ft.Text(SECCIONES[0][0], size=18, weight=ft.FontWeight.BOLD, color=colors["text"])
    cuerpo = ft.Text(SECCIONES[0][1], size=13.5, color=colors["text"], selectable=True)
    lista = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)

    def mostrar(seccion):
        def handler(e=None):
            titulo.value, cuerpo.value = seccion
            page.update()
        return handler

    def pintar_lista(consulta=""):
        encontradas = buscar_secciones(consulta)
        lista.controls = [
            ft.TextButton(t, on_click=mostrar((t, x)),
                          style=ft.ButtonStyle(color=colors["primary"]))
            for t, x in encontradas
        ] or [ft.Text("No encontré eso. Prueba con otra palabra.",
                      size=12.5, color=colors["secondary"])]

    def al_buscar(e):
        pintar_lista(e.control.value)
        page.update()

    pintar_lista()
    buscador = ft.TextField(
        label="Buscar en la ayuda", hint_text="Ej.: fiado, turno, impresora",
        on_change=al_buscar, autofocus=True,
    )
    dlg.title = ft.Text("Ayuda de Mi POS", color=colors["text"])
    dlg.content = ft.Row(
        [
            ft.Column([buscador, lista], width=230, spacing=8),
            ft.Column([titulo, cuerpo], width=520, spacing=8,
                      scroll=ft.ScrollMode.AUTO),
        ],
        width=780, height=520, spacing=16,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )
    dlg.actions = [ft.TextButton("Cerrar", on_click=lambda e: _cerrar(page, dlg))]
    page.overlay.append(dlg)
    dlg.open = True
    page.update()
    return dlg


def _cerrar(page, dlg):
    dlg.open = False
    page.update()
