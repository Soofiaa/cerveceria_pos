"""Ayuda dentro de la app: el manual visual, sin salir de Mi POS.

Pastilla flotante «? Ayuda» abajo a la derecha, visible para administrador y cajero.
Abre un visor con las páginas del manual dibujado (assets/manual/),
índice por tema, buscador que salta a la página y zoom. No toca datos.

Las páginas son imágenes WebP de 1200 px (se regeneran con
scripts/generar_manual_ayuda.py); el PDF original viaja al lado para
abrirlo o imprimirlo desde el visor de Windows.
"""

import base64
import hashlib
import io
import os
import unicodedata
import webbrowser
import zipfile

import flet as ft

# Índice lateral: (tema en lenguaje simple, página 1-based del manual).
INDICE = [
    ("Portada", 1),
    ("Instalar, versión y diagnóstico", 2),
    ("Primera vez: Modo local o restorán", 3),
    ("Usuarios y PIN", 4),
    ("Vender", 5),
    ("Producto común, código desconocido y nombre del ticket", 6),
    ("Cobrar", 7),
    ("Descuentos con PIN", 8),
    ("Clientes y fiado", 9),
    ("Mesas y dividir cuenta", 10),
    ("Productos y stock", 11),
    ("Ver el inventario", 12),
    ("Packs y compuestos", 13),
    ("Compras", 14),
    ("Proveedores", 15),
    ("Kardex, ajustes y mermas", 16),
    ("Devoluciones, anulaciones y borrados", 17),
    ("Cerrar el turno y Reportes", 18),
    ("Planillas CSV", 19),
    ("Configuración: negocio y venta", 20),
    ("Varias cajas", 21),
    ("Si se cae la Caja 1 o la red", 22),
    ("Impresora, comprobantes y cajón", 23),
    ("Licencia y respaldos", 24),
    ("Boleta electrónica (opcional)", 25),
    ("Si algo sale mal", 26),
]

TOTAL_PAGINAS = 26
ANCHO_BASE = 700          # ancho de la página al 100% (ajusta al visor)
ZOOM_MIN, ZOOM_MAX, ZOOM_PASO = 0.7, 2.0, 0.15

# Texto de cada página, solo para que el buscador salte a la correcta.
# Lo genera scripts/generar_manual_ayuda.py; no editar a mano.
TEXTO_PAGINAS = ['GUÍA PARA TU LOCAL · SIN PALABRAS TÉCNICAS\nManual\nMi\xa0POS\nVender, atender mesas, conocer a tus clientes y llevar tu\ninventario y cerrar el día, paso a paso y con dibujos de\ncada pantalla.\nMi POS — Caja\nTurno abierto\n🔍 Buscar producto o pasar el lector…\nBebida 1,5 L\nPan amasado\nQueso por peso\nCafé\nHuevos x12\n2 × Bebida 1,5 L\n$3.980\nQueso · 350 g\n$3.150\nCliente\n🔍 Elegir · + Nuevo\nTotal\n$7.130\nCobrar · F4\nPantalla de ejemplo. Tus productos y precios serán los de tu local.\nEn este manual\nLo más importante\nTus productos y ventas quedan\nguardados en tu computador.\nActualizar o desinstalar el programa no\nborra tus datos.\nSi te pierdes, vuelve a esta página: cada\ntema parte con un dibujo de la pantalla.\nInstalar y partir por primera vez\n✓\nVender y cobrar\n✓\nDescuentos, clientes, mesas y fiado\n✓\nProveedores y compras\n✓\nInventario, packs, compras y kardex\n✓\nDevoluciones, cierre y reportes\n✓\nConfiguración completa y varias\ncajas\n✓\nQué hacer si algo sale mal\n✓\nMi POS · Manual completo\n1\n', 'PASO 1 · INSTALAR\nInstalar Mi POS en el computador\n¿Por qué sale ese aviso?\nMi POS es un programa nuevo y\nWindows aún no lo conoce. Es normal y\npasa solo la primera vez.\nWindows protegió tu PC\n✕\nWindows SmartScreen impidió que se\niniciara una aplicación desconocida.\nMás información\nEjecutar de todas formas\nNo ejecutar\n📁 ¿Dónde quedan mis datos?\nEn la carpeta MiPOS de tu usuario. Por\neso actualizar el programa no borra\nproductos ni ventas.\nAbre el archivo MiPOS-Setup que te\nenviaron.\n1\nSi Windows muestra un aviso azul, toca\nMás información y después Ejecutar\nde todas formas.\n2\nSigue el asistente con Siguiente. No\npide clave de administrador.\n3\nAl terminar, abre Mi POS desde el\nescritorio o el menú Inicio. Parte en\npantalla completa, ocupando todo el\ncomputador.\n4\nMi POS · Instalar\n2\nQué versión tienes y cuándo hay una nueva\nAbajo a la izquierda, en POS, y en la pantalla de entrada dice Mi POS y su número.\nTócalo para ver también la versión de la Caja 1: todas las cajas deben tener la misma.\nSi sale una versión nueva, aparece una franja arriba. Puedes seguir vendiendo: con\nAhora no se cierra, y con Ver descarga se abre la página del instalador.\nMi POS no se actualiza solo. Con el turno cerrado: primero la Caja 1, luego las demás.\nEnviar diagnóstico: si algo falla y necesitas ayuda\n1) Toca Mi POS y su número, en POS o en la pantalla de entrada (o ve a Configuración ›\nLicencia › Registro de errores) y luego Enviar diagnóstico.\n2) Elige dónde guardar el archivo. 3) Adjúntalo tú por WhatsApp o correo a soporte.\nLleva la versión, el estado de esa caja y sus errores. No lleva PIN, claves, ventas, productos\nni clientes, y Mi POS no lo envía solo. Haz uno en cada caja que falle.\n', 'PASO 2 · PRIMERA VEZ\nDejar el local listo en 4 pasos\nCajero\nAdministrador\nVende y ve\nproductos\n✓\n✓\nConfigura el\nlocal\n—\n✓\nVe reportes y\nanula ventas\n—\n✓\nModo de trabajo\n🛒\xa0 Modo local\nAlmacén, supermercado, cervecería. Sin\nmesas: parte vendiendo.\n🍽️\xa0 Modo restorán\nCon mesas, parte en Mesas y puedes dividir\nla cuenta.\nSe puede cambiar cuando quieras. No borra\nproductos ni ventas. En Modo local no se ven las\nmesas ni la propina; en Modo restorán sí.\n🎨 Cambiar los colores\nEn Configuración eliges el tema que te\nguste: Flor de lila, Pétalo, Brisa marina,\nCafé con leche, Ámbar dorado, Menta\nfresca, Noche de lilas, Verde almacén,\nNaranjo de barrio o Rojo mercado.\nCrea el administrador: tu nombre y un\nPIN de 4 a 6 números. Ese PIN es tu\nclave para entrar: no lo compartas.\n1\nElige cómo trabaja tu local: Modo local\n(almacén, supermercado, cervecería: sin\nmesas, parte vendiendo) o Modo\nrestorán (con mesas y dividir cuenta). Se\npuede cambiar cuando quieras en\nConfiguración → Negocio, sin borrar\nproductos ni ventas.\n2\nEn Configuración → Negocio completa\nnombre del local, RUT, dirección y\nteléfono. Salen en los comprobantes. Ahí\ntambién eliges el logo con el botón\n«Elegir imagen».\n3\nCrea los usuarios de tu equipo en\nUsuarios.\n4\nMi POS · Primera vez\n3\n', 'EQUIPO · USUARIOS Y PERMISOS\nEl cajero entra sin PIN; el administrador, con PIN\nCada uno entra con su nombre. El\ncajero toca su nombre y entra, sin PIN;\nasí cada venta queda a su nombre. No\ncompartas el PIN de administrador: con\nél se configura, se anula y se ve la plata.\nPuede…\nCajero\nAdmin.\nVender, cobrar y ver\nproductos e inventario\n✓\n✓\nAbrir y cerrar su turno,\nanotar movimientos\n✓\n✓\nCrear o editar\nproductos y precios\n—\n✓\nCompras, ajustes,\nmermas y kardex\n—\n✓\nDescuento: pedirlo /\nautorizarlo con PIN\nPide\nAutoriza\nAnular o devolver\nventas\n—\n✓\nReportes,\nconfiguración y\nrespaldos\n—\n✓\nCambiar de usuario sin cerrar la caja\nToca Cambiar usuario: aparece la pantalla de entrada. La otra persona toca su nombre y\nentra: si es cajero, sin PIN; si es administrador, pone su PIN. Si tocas Cancelar, sigues con\ntu sesión tal como estaba, sin perder la venta que llevabas. Haz el cambio cuando entra o\nsale alguien del turno, para que las ventas queden a su nombre.\nComo administrador, entra a Usuarios\ny toca crear usuario.\n1\nEscribe su nombre y elige Cajero o\nAdministrador. Solo al administrador se\nle pone un PIN de 4 a 6 números; el\ncajero no lleva PIN.\n2\nPara cambiar el PIN de un administrador\no desactivar a alguien que ya no trabaja,\nvuelve a Usuarios y edítalo ahí.\n3\nMi POS · Usuarios\n4\nPIN para los cajeros (opcional)\nViene apagado. Si lo enciendes en Configuración › Venta, cada cajero crea su propio PIN\nla próxima vez que entre, y desde ahí se lo pide en todas las cajas.\nEse primer PIN lo aprueba un administrador: escribe el suyo ahí mismo, en esa pantalla.\nTras 5 intentos malos, esa persona espera hasta 10 minutos; las demás entran normal.\n¿Lo olvidó? En Usuarios toca Borrar PIN y creará otro al entrar, también con aprobación.\n', 'DÍA A DÍA · VENDER\nVender es buscar, tocar y cobrar\n⌨️ Atajos de teclado\n⚖️ Productos por peso\n¿Te equivocaste en una venta? Un administrador puede anular la venta completa o\ndevolver parte de ella desde Reportes. Nada se borra sin dejar registro.\n👤 Cambiar de usuario\nAl tocar Cambiar usuario aparece la pantalla de entrada con botón Cancelar: si cancelas,\nsigues con tu sesión tal como estaba. Solo cambia cuando la otra persona entra con su\nnombre (el administrador, además, con su PIN).\nAbre el turno con el fondo de caja: la plata con la que partes el día.\n1\n2\nSi quieres, elige el cliente en la fila Cliente (con la lupa 🔍 para buscarlo o + Nuevo para\ncrearlo). La venta queda a su nombre pague como pague.\n3\n4\nEntrega el comprobante si lo piden.\n5\nToca Cobrar y elige cómo pagan. ¿No paga ahora? Toca Dejar fiado (página 7).\nAyuda, siempre arriba\nEl botón Ayuda está en la barra de arriba, junto a Cambiar usuario, en todas las\npáginas. Abre este manual: elige un tema o busca por palabra.\nAl abrir el programa\nVerás «Abriendo Mi POS…» mientras se preparan tus datos. Si algo falla, la pantalla\nte dice qué pasó y qué hacer. Tus ventas no se borran.\nF12\ncobrar\nF3\nProductos\nF2\nbuscar\nSupr\nquitar producto\nEsc\ncancelar\nF1\ncobrar e imprimir\nF2\nsin imprimir\nEscribe cuánta plata lleva: 1000. Mi\nPOS calcula los gramos. ¿Ya lo pesaste?\nToca Por peso: 350 o 0,350.\nBusca por palabras («coca 1500»), escanea el código de barras o escribe #hue si tiene\ncódigo corto. Elige con flechas y Enter, o toca el resultado.\nConsultar precio, sin vender\nToca Consultar precio (o F6): busca por palabras, #hue o con el lector. Precio en grande, sin agregar.\n', 'DÍA A DÍA · CASOS ESPECIALES\nProducto común y código desconocido\nProducto común: lo que no está\nen la lista\nPasaste un código que Mi POS\nno conoce\nCrear productos es de administrador. Si eres\ncajero, pide que te lo creen o usa Producto\ncomún por esta vez.\nCaja\nTurno abierto\nBuscar producto…\nProducto común\n🔍 Cliente\nProducto común · «Arreglo de la vecina»\n$2.500\nTotal\n$2.500\nSirve para el producto ocasional, sin\ncrear ficha.\n✓\nNo descuenta inventario, porque no\nes un producto de tu lista.\n✓\nSi lo vendes seguido, mejor créalo en\nProductos: así controlas precio y\nstock.\n✓\nMi POS avisa que ese código no\nexiste y ofrece «Crear producto\ncon este código».\n1\n2\nEl producto queda creado y\nagregado a la venta. La próxima\nvez, el lector lo reconoce solo.\n3\nMi POS · Casos al vender\n6\nPor peso, con o sin balanza: al tocar un producto por peso, escribe cuánta plata lleva\nel cliente (1000) o toca Por peso y escribe los gramos (350). Lo demás se calcula solo.\nPonle nombre a un ticket (opcional)\nHaz doble clic en el ticket, en la lista de la izquierda, y escribe un nombre: «Señora Rosa».\nSirve si tienes varios abiertos. Si lo dejas vacío, vuelve a «Ticket» y su número.\nLas mesas conservan su nombre.\nPara vender algo que no está en el\ncatálogo, escribe 0 y Enter: se abre\nProducto común para escribir el nombre y\nel precio a mano. Con Esc cancelas.\nCompleta nombre, precio y, si\nquieres, código corto (y stock) y\nguarda.\nCódigo corto: #hue\nEn Productos, al crear o editar, escribe un código corto en la ficha: por ejemplo HUE para los huevos. Al\nvender o consultar precio escribe #hue y Enter. El # no es parte del código guardado: solo avisa que lo\nescrito es un código corto. El código de barras sigue con el lector, y en la etiqueta de precio sale #HUE.\n', 'DÍA A DÍA · COBRAR\nCómo puede pagar tu cliente\nCobrar\n$7.130\n💵\nEfectivo\n💳\nCrédito\n🏧\nDébito\n📲\nTransferencia\n¿Con cuánto paga? \xa0$10.000\nVuelto\n$2.870\nCada forma de pago es una tarjeta grande con\ndibujo: tócala y queda marcada.\nPago mixto: una parte en efectivo y otra con tarjeta,\npor ejemplo.\n🪙 Redondeo en efectivo\nEs el redondeo legal, automático:\nTermina en\nQué pasa\n1 a 5\nBaja a la decena\n6 a 9\nSube a la decena\nEjemplo: $7.133 se cobra $7.130; $7.137 se\ncobra $7.140.\n🙏 Propina (restorán y cafetería)\nEn Modo restorán viene apagada.\nActívala en Configuración → Venta →\n«Permitir propina». En Modo local ni\nsiquiera se ve. Al cobrar sugiere el 10% y\nse puede cambiar o quitar. La propina no\ncuenta como venta: en Reportes se ve\naparte, como «Propinas».\n📒 \nMi POS · Cobrar\n7\nLa propina, al detalle\nSe sugiere el 10% del total ya con descuento: si quedó en $18.000, sugiere $1.800.\nAl dividir por monto también está: se suma al total y se reparte según lo que paga cada\nuno, con su forma de pago. En el comprobante sale en su propia línea, antes del TOTAL.\nCobrar e imprimir (F1)\nCobrar sin imprimir (F2)\n🧩\nMixto\nDejar fiado: queda pendiente, no se cobra\nFiar tiene su propio botón debajo de Cobrar: «Dejar fiado», con el total ya con\ndescuento. Elige el cliente (la lupa lo busca) o crea uno nuevo. Antes de confirmar ves\nla deuda anterior, esta compra y la deuda nueva. Al confirmar, la venta queda\nguardada y la deuda sumada. Cancelar no cambia nada.\nDespués de cobrar\nNo sale ningún aviso: la barra queda lista para el siguiente cliente. Monto recibido vacío: pagaron justo.\nEl vuelto y el comprobante quedan en «Último comprobante», bajo el total.\n', 'DÍA A DÍA · DESCUENTOS\nDescuento antes de cobrar, a la vista\nReglas simples: el descuento nunca\npuede ser igual o mayor que el total, y\nqueda registrado quién lo autorizó. Cada\nticket o mesa guarda su propio\ndescuento.\nCaja\nTicket\nSubtotal\n$12.000\nDescuento −10%\n−$1.200\nTotal\n$10.800\nDescuento · opcional\nSin descuento\n5%\n10%\n15%\nOtro %\nMonto $\nMotivo (opcional): cliente frecuente\nPIN de administrador: ••••\nCliente\n🔍 Elegir · + Nuevo\nCobrar $10.800\nPantalla de ejemplo. En el comprobante y en Reportes\nel descuento se ve como línea aparte.\nArma la venta normal. Bajo el total está\nla tarjeta Descuento · opcional.\n1\nToca un atajo: 5%, 10% o 15%. O elige\nOtro % o Monto $ y escribe el valor. El\nmotivo es opcional.\n2\nEl total se actualiza al tiro: ves el subtotal\ntachado, el descuento en verde y el total\nneto. El botón Cobrar muestra ese total.\n3\nSi eres cajero, la tarjeta pide el PIN de\nun administrador. Sin ese PIN, el\ndescuento no se aplica.\n4\nCobra como siempre. En el cuadro de\ncobro el descuento ya no se edita: solo\nse ve el resumen. Para cambiarlo,\ncancela y edita la tarjeta.\n5\nMi POS · Descuentos\n8\n', 'DÍA A DÍA · CLIENTES\nClientes: notas, deudas y abonos en un solo lugar\nEl apartado Clientes reemplaza al antiguo cuaderno de fiados. Sirve aunque tu local\nno fíe: guarda datos y notas de cada cliente.\nNotas útiles: «prefiere sin cilantro»,\n«paga los viernes», su dirección para\ndespachos. Notas de trabajo para el\nequipo, no datos delicados.\nClientes\n+ Nuevo cliente\n🔍 Buscar por nombre, teléfono o nota…\nDon Pedro\nDebe $12.500\nVecina Marta\nDebe $4.300\nDon Jorge\nSin deuda\nRegistrar abono\nEn la venta\nLa fila Cliente tiene Elegir cliente, la\nlupa 🔍 para buscar y + Nuevo para\ncrear. Si el elegido debe, se ve su «Debe\n$X» en rojo también ahí. La venta queda\nasociada al cliente pague como pague:\nefectivo, tarjeta, transferencia o fiado.\nBusca por nombre, teléfono o nota, o\ncrea uno con Nuevo cliente.\n✓\nQuien debe va primero en la lista,\nmarcado en rojo con su pastilla «Debe\n$X». Sin deuda: pastilla verde «Sin deuda».\n✓\nEn la ficha de cada cliente ves su nota, su\ndeuda, sus últimas compras y el historial\nde fiados y abonos.\n✓\nRegistrar abono: elige la tarjeta Efectivo\no Tarjeta y el monto. Puede ser parcial o\ntotal.\n✓\nCon Usar en el ticket actual lo dejas\nelegido en la venta y vuelves a la caja.\n✓\nMi POS · Clientes\n9\n', 'MODO RESTORÁN · MESAS\nMesas con su cuenta, dividir sin enredos\n🍽️ Mesas\nMesa 1\nLibre\nMesa 2\n$18.400\nMesa 3\nLibre\nMesa 4\n$6.900\nMesa 5\nLibre\nMesa 6\n$24.100\n🧾 Dividir la cuenta\nDividir cuenta · Mesa 2\nPor consumo\nPor monto\n✓ Completo × 1\n$3.990\n✓ Bebida × 1\n$1.990\nQueda en la mesa\n$12.420\n¿Un cliente de la mesa quiere fiar su parte? En el\ncobro eliges Fiado y su nombre en «Cliente del fiado»,\nEn Modo restorán la app parte en Mesas.\nEn Modo local las mesas no se ven.\n✓\nCada mesa tiene su cuenta y su nombre:\ntócala para abrirla o seguir agregando. El\nMostrador es fijo.\n✓\nEl descuento y el cliente son de cada\nmesa: cambiar de mesa no los mezcla.\n✓\nPor consumo: marcas lo que paga esta\npersona y el resto queda en la mesa.\n✓\nPor monto: repartes el total entre varios,\ncada uno con su forma de pago. Hay botón\nde partes iguales.\n✓\nEl descuento de la mesa se hereda en la\ndivisión, sin duplicarse.\n✓\nMi POS · Mesas\n10\nCobrar subcuenta\nigual que en «Dejar fiado».\n', 'PRODUCTOS E INVENTARIO\nTus productos, precios y stock\n⚠️ Insignia de stock bajo\nSin avisos que interrumpan al entrar: el\nbotón Productos lleva una insignia con\nel número de productos bajos —ámbar\nsi están bajo el mínimo, roja si alguno\nllegó a cero—. Dentro de Productos, un\naviso suave te deja tocar «Ver solo\nestos» para filtrarlos.\nProductos \n2\n+ Nuevo\n🥤 Bebida 1,5 L\n$1.990 · 24\n🍞 Pan amasado\n$350 · 60\n🧀 Queso por peso\n$8.990/kg\n☕ Café\nquedan 3 ⚠️\n🏷️ Etiquetas\n🏷️ Etiquetas con precio\n✓\nCompras registra lo que entra y actualiza\nel costo promedio solo.\n✓\n✓\nSin inventario: apágalo en Configuración\n→ Venta, o por producto con «Llevar\ninventario» en su ficha (no descuenta ni\navisa stock bajo).\n✓\nEn la página siguiente: cómo ver el\ninventario paso a paso.\n✓\nMi POS · Productos\n11\nOcultar el precio de compra\nToca el ojo junto a Compra y el costo queda tapado (••••), también en la\nficha del producto. Tócalo de nuevo para verlo. Mi POS recuerda cómo lo dejaste.\nEn Productos, botón Etiquetas: marca\nlos productos y las copias, mira cómo\nqueda la hoja y toca Imprimir o\nGuardar PDF.\nEtiquetas en hojas o en rollo\n«ajustar a la página». Rollo: elige tu impresora de etiquetas. Mi POS reconoce el papel\nque tiene puesto y, si algo no calza, te dice qué cambiar.\nEtiqueta manual, sin crear producto\nEn Etiquetas escribe nombre, precio y copias: sale igual que las demás, sin guardar producto.\nEn Productos creas y editas: nombre, precio,\ncosto, código de barras, código corto (ej.\nHUE), foto y stock mínimo.\nCada producto puede llevar foto, categoría y\ncódigos: el corto se escribe con #, como #hue.\nCarta, Oficio o A4: 3 etiquetas grandes por fila, con nombre, precio y fecha, sin código de\nbarras. Si tiene código corto, sale como #HUE. La vista previa muestra la hoja tal como saldrá.\n', 'PRODUCTOS · VER EL INVENTARIO\nCómo ver cuánto stock te queda\nProductos — tu inventario\nBuscar…\nBebida 1,5 L\n$1.990 · quedan 24\nPan amasado\n$350 · quedan 60\nQueso por peso\n$8.990/kg · quedan 4,2 kg\nCafé\nquedan 3 · stock bajo\nHuevos x12\nAGOTADO\nStock bajo y agotado\nCada producto tiene un stock mínimo\nque tú defines. Al llegar a ese número,\nMi POS lo marca, suma a la insignia del\nbotón Productos y lo lista en el aviso\nsuave con «Ver solo estos». En cero la\ninsignia se pone roja y el producto se\nmarca AGOTADO.\nEl stock se mueve solo\nVender resta, registrar una compra\nsuma, y una devolución puede volver al\nstock. No tienes que contar a mano cada\ndía: revisa la lista y usa la lista de\ncompras para pedir lo que falta.\n¿No ves el stock? Puede que el inventario esté apagado en Configuración → Venta →\nUsar inventario. Al encenderlo vuelve a verse tal como estaba: apagarlo nunca borra tus\ndatos.\nToca la pestaña Productos. Esa lista es tu inventario: cada fila muestra el producto, su\nprecio y cuánto queda.\n1\n2\nLee el número junto al precio: «$1.990 · 24» significa que quedan 24 unidades. En\nproductos por peso verás los kilos que quedan.\n3\nMi POS · Inventario\n12\nBusca por nombre, código de barras o código corto (#hue) en el buscador de arriba para\nencontrar uno rápido.\n', 'PRODUCTOS · PACKS\nPacks y productos compuestos\nUn pack se vende como un solo producto, pero descuenta sus componentes del\ninventario. Ejemplo: «Promo completo + bebida» descuenta 1 pan, 1 vienesa y 1\nbebida.\nOjo: el pack no tiene stock propio; su\ndisponibilidad depende de los\ncomponentes. Si se acaba un\ncomponente, no se puede armar el pack.\nEditar producto · Es pack\nPromo completo + bebida · $3.990\nPan de completo\n× 1\nVienesa\n× 1\nBebida lata\n× 1\nAgregar componente\nSirve también para combos, cajas surtidas o platos\narmados con ingredientes que llevas en inventario.\nEn Productos, crea el producto y marca\n«Es pack».\n1\nPonle su precio de venta, como a\ncualquier producto.\n2\nAgrega los componentes y cuántas\nunidades de cada uno lleva.\n3\nGuarda. En la caja se vende tocándolo,\nigual que los demás.\n4\nMi POS · Packs\n13\n', 'INVENTARIO · COMPRAS\nRegistrar lo que entra al local\nSi el costo que escribes es igual o mayor\nque el precio de venta, Mi POS avisa.\nRevisa: puede ser un error de tipeo o que\ntoca subir el precio.\nNueva compra\nProveedor (opcional): Distribuidora Sur\nBebida 1,5 L × 24\ncosto $1.200\nCafé × 10\ncosto $3.500\nTotal compra\n$63.800\nGuardar compra\n¿Te equivocaste en una compra?\nUn administrador puede anularla,\nsiempre que el stock de esos productos\ntodavía alcance para descontarla. Si ya\nvendiste parte, primero ajusta el stock.\nComo administrador, entra a Compras y\ncrea una compra nueva.\n1\nAgrega cada producto con su cantidad y\nel costo que pagaste. El proveedor se\nelige de tu lista de Proveedores (página\nsiguiente) o se crea al tiro; el documento\nes opcional.\n2\nGuarda: el stock sube solo y el costo\npromedio se actualiza.\n3\nMi POS · Compras\n14\n', 'INVENTARIO · PROVEEDORES\nProveedores: su ficha, sin buscar en el celular\n¿Ya no le compras? Desactiva el\nproveedor en su ficha: deja de aparecer\nal registrar compras, pero su historia\nqueda guardada.\nDistribuidora Sur\nEditar\nContacto\nMaría · +56 9 1234 5678\nCorreo\nventas@ejemplo.cl\nSitio web\nejemplo.cl\n📞 Llamar\n✉️ Correo\n🌐 Sitio web\nQué le compramos y a qué precio\nBebida 1,5 L\núltimo $1.200 · antes $1.150\nCafé\núltimo $3.500 · 10 veces\nNueva compra\n«Qué le compramos y a qué precio» se arma solo\ndesde tus compras: último costo, costo anterior, veces\ny cantidad total. No tienes que escribirlo.\nEn Compras, toca Proveedores y luego\nNuevo.\n1\nGuarda su nombre y lo que tengas:\ncontacto, teléfono, correo, sitio web,\ndirección y notas.\n2\nDesde la ficha puedes llamar, mandar\ncorreo o abrir su sitio web con un\ntoque, si guardaste el dato.\n3\nCon Nueva compra en la ficha, la\ncompra parte con ese proveedor ya\nelegido.\n4\nMi POS · Proveedores\n15\n', 'INVENTARIO · KARDEX Y AJUSTES\nKardex: la historia de cada producto\nEl kardex es el historial de movimientos de un producto: cada entrada y salida con\nsu fecha y el saldo que quedó. Sirve para responder «¿por qué quedan 3 si compré\n24?».\nKardex · Bebida 1,5 L\nFecha\nMovimiento\nEntra\nSale\nQuedan\n02-12\nCompra\n+24\n24\n03-12\nVentas del día\n−9\n15\n04-12\nMerma · se quebró una\n−1\n14\n05-12\nAjuste · conteo físico\n−2\n12\nAjuste de stock\nMermas\nLo que se pierde sin venderse —se\nquebró, venció, se echó a perder— se\nregistra como merma con su motivo. Así\ntu ganancia real no se infla y sabes\ncuánto pierdes.\nMi POS · Kardex\n16\nContaste el estante y no coincide con el\nsistema: un administrador registra un\najuste con la diferencia y el motivo,\nno con el total. Queda en el kardex,\nnada se borra en silencio.\n¿Qué número escribo en el ajuste?\nLa app suma lo que escribes al stock que ya tiene. Escribe solo la diferencia:\nlo que contaste, menos lo que dice el sistema. Si sobra en el sistema, va con signo menos.\nEl sistema dice\nContaste\nEscribes\nQueda en\n50\n12\n-38\n12\n12\n15\n3\n15\nOjo: si tienes 50 en el sistema, contaste 12 y escribes 12, el stock queda en 62.\nSi te pasa, haz otro ajuste por la diferencia: -50.\nMientras escribes, la app muestra «Quedará en»: tiene que ser lo que contaste.\n', 'DÍA A DÍA · DEVOLUCIONES\nDevolver parte de una venta, o anularla\nDevolución parcial\nDevolver de la venta #128\nBebida 1,5 L × 2\ndevolver 1\nPan amasado × 4\ndevolver 0\n✓ Vuelve al stock\nA devolver\n$1.990\nConfirmar devolución\nAnular la venta completa\nSi la venta entera estuvo mal, un\nadministrador la anula desde Reportes.\nSe revierte todo, incluido el fiado si era\nfiada, y queda el registro de quién la\nanuló.\nComo administrador y con el turno\nabierto, busca la venta en Reportes y\ntoca Devolver.\n1\nMarca qué productos vuelven y cuántos\n(en productos por peso, los gramos).\n2\nElige si el producto vuelve al stock o no\n—por ejemplo, si volvió abierto, no\nvuelve—.\n3\nConfirma: la plata sale del turno actual y\nqueda registrada la devolución.\n4\nSi la venta era fiada, primero baja la deuda\ndel cliente en Clientes.\n✓\nSi tenía descuento, se devuelve lo que\nrealmente pagó por eso.\n✓\nUna venta con devoluciones ya no se anula\ncompleta: se sigue devolviendo por partes.\n✓\nMi POS · Devoluciones\n17\nSi la venta tuvo propina\nDevolver todo devuelve también la propina completa: si pagó $11.000 con $1.000 de\npropina, entregas $11.000. Si devuelves una parte, vuelve la misma parte de la propina:\nmedia venta, media propina. El cierre y los reportes la descuentan solos.\nMi POS marca la forma con que pagó. Una venta por transferencia se devuelve en efectivo\no tarjeta.\nReportes › Borrados: lo quitado o rebajado sin cobrar\nCada producto quitado o ticket limpiado o eliminado queda anotado con quién, cuándo,\nqué producto, cuánto valía y en qué caja. Lo ve solo el administrador, por fechas.\nNo impide borrar ni acusa a nadie: equivocarse es normal. Sirve para ver lo que se repite.\nTambién las rebajas: si bajas de 10 a 1, quedan 9 y su valor. Subir no se anota.\nLo que se borra o rebaja sin conexión llega al volver la Caja 1.\n', 'FIN DEL DÍA\nCerrar el turno y ver cómo te fue\n🌙 Cierre del turno\n💸 Movimientos de caja\nLa plata que entra o sale y no es una\nventa —pagar al repartidor, retirar para\nel banco— se anota con Movimiento de\ncaja. Así el cierre cuadra.\nCierre de turno\nEfectivo esperado\n$86.400\nEfectivo contado\n$86.400\nDiferencia\n$0 ✓\nTarjeta (aparte)\n$54.200\n📊 Reportes\nVentas, ganancia, margen, productos\nmás vendidos, propinas e historial de\nturnos. Solo el administrador los ve.\nPuedes exportarlos a CSV (planilla) o PDF\npara tu contador.\n🛟 Respaldos automáticos\nMi POS respalda solo, todos los días.\nPara volver a un respaldo anterior:\nConfiguración → Licencia →\nRespaldos, como administrador y con el\nturno cerrado.\nToca Cerrar turno.\n1\nCuenta el efectivo y escribe cuánto hay.\nMi POS no te muestra lo esperado antes,\npara que el conteo sea honesto.\n2\nAl cerrar ves esperado, contado y\ndiferencia. La tarjeta va aparte.\n3\nMi POS · Cierre y reportes\n18\nTodo lo que informa el cierre\nAdemás del efectivo ves, cada uno en su línea, lo pagado con tarjeta y por\ntransferencia, lo fiado, los abonos con tarjeta y las propinas. Tarjeta, transferencia y\nfiado no están en el cajón: no cambian el efectivo esperado, solo se informan.\nEn Reportes, la línea Cuadre explica cada diferencia: el listado de ventas, menos las\ndevoluciones, es igual al total vendido más las propinas.\nCerrar sin contar el efectivo\nSi en tu local no cuentan la plata al cerrar, un\nadministrador puede apagar «Contar el efectivo al\ncerrar turno» en Configuración, pestaña Venta.\nAl cerrar ya no se pide el monto: el turno queda\nmarcado «sin conteo», se guarda lo que debería\nhaber y no aparece ninguna diferencia.\nReportes por partes\nResumen: total vendido, ganancia, margen y más vendidos. Ventas: el listado, con Anular, Devolver una \nparte y Detalle; las de hoy también en el POS, Ventas de hoy. Horas y días: tus horas punta y tus días más \nfuertes de un vistazo. Además: Turnos, Borrados y Lista de compras.\n', 'DATOS · PLANILLAS\nImportar y exportar productos\nPuedes cargar muchos productos de una vez desde una planilla Excel (.xlsx) o CSV, y\ntambién sacar tus datos en CSV.\nImportar productos\nLas celdas vacías no pisan los valores actuales.\nSi el inventario está apagado, las columnas de\nstock se ignoran. Tus fotos de producto no se\npierden al importar.\nExportar\nGuarda los archivos donde quieras: son\ntuyos y sirven de respaldo extra para tu\ncontador.\nAntes de importar algo grande: revisa el resumen con calma; las filas con error no se\naplican y te dice por qué. Prueba primero con pocas filas si es tu primera vez.\nExporta primero tu lista actual: ese\narchivo es la plantilla con las\ncolumnas correctas.\n1\n2\nEn Productos, toca Importar\nlista… y elige el archivo. Revisa el\nresumen —nuevos, actualizados y\nfilas con error— y confirma. Nada\nse aplica sin confirmar, y antes se\nguarda un respaldo automático. Al\nimportar verás el avance: no\ncierres Mi POS hasta el resumen.\n3\nProductos: tu lista completa con\nprecios y stock.\n✓\nReportes: ventas del período, con\ndevoluciones como filas negativas en\nsu fecha.\n✓\nLista de compras: lo que está bajo el\nstock mínimo, para pedir al\nproveedor.\n✓\nMi POS · Planillas\n19\nCompleta o corrige filas en la\nplanilla: nombre, precio, costo,\ncódigo, código corto, stock.\n', 'CONFIGURACIÓN · NEGOCIO Y VENTA\nConfiguración, pestaña por pestaña (1 de 3)\nSolo el administrador entra a Configuración.\n⚠️ Tienes cambios sin guardar. Toca Guardar para aplicarlos; si sales sin guardar, se\nperderán.\nAl cambiar cualquier ajuste aparece ese aviso y el botón pasa a «Guardar cambios» destacado.\nSi intentas salir sin guardar, Mi POS pregunta: Guardar, Descartar o Seguir editando. El modo y\nel tema se aplican al tiro y no marcan cambios pendientes.\nPestaña Negocio\nPestaña Venta\nRegla de oro: apagar una función la esconde, no borra su historia. Puedes volver a\nencenderla cuando quieras y todo sigue ahí.\nNombre del local, RUT, dirección y\nteléfono: salen en los\n✓\nLogo: botón «Elegir imagen» para\nponer el de tu local.\n✓\nModo de trabajo: Modo local o\nModo restorán, cambiable cuando\nquieras sin borrar nada. El nombre\nde las cuentas sigue al modo: Ticket\nen local, Mesa en restorán.\n✓\nTema visual: los 10 colores —Flor de\nlila, Pétalo, Brisa marina, Café con\nleche, Ámbar dorado, Menta fresca,\nNoche de lilas, Verde almacén,\nNaranjo de barrio y Rojo mercado—.\n✓\nMesas y propina: solo se ven en\nModo restorán. En Modo local esa\nparte ni aparece, para no confundir.\n✓\nPermitir fiados: si tu local no fía,\npara notas y datos.\n✓\nPermitir propina: sugiere 10% al\ncobrar; se puede cambiar o quitar.\n✓\nUsar inventario: apagado, no se\nmuestra ni se mueve el stock; tus\ndatos quedan guardados.\n✓\nMi POS · Configuración\n20\napágalo y desaparece el botón\nDejar fiado. Clientes sigue\ncomprobantes. El RUT es opcional.\nTambién en la pestaña Venta\nContar el efectivo al cerrar turno: apagado, el cierre queda marcado «sin conteo».\nPedir PIN a los cajeros: viene apagado; encendido, cada cajero crea el suyo (página 4).\n', 'CONFIGURACIÓN · CAJAS\n¿Segunda caja? Se conecta a la primera\nLa primera caja es la principal y guarda los datos. Las demás se conectan a ella\npor la red del local, sin cables raros: solo necesitan estar en la misma WiFi.\nMi POS\nCaja principal (PC)\nGuarda productos y ventas\n⇄\nMi POS\nCaja 2 (PC)\nVende conectada a la principal\n⇄\nMi POS\nCaja 3 (PC)\nVende conectada a la principal\nLas tres cajas son computadores (PC) del local, conectados por la misma red WiFi.\n🔑 Licencia\nEn Configuración → Licencia puedes pegar el código que te enviaron o cargar el archivo\nde licencia. Mi POS verifica si es válida y te dice de qué tipo es antes de guardarla.\nEn el PC nuevo entra a Configuración → Cajas y elige «Una caja adicional». En el\nprincipal, la misma pestaña muestra su dirección y clave.\n1\nEscribe la dirección y la clave que muestra la caja principal.\n2\nListo: vende igual que la principal, con los mismos productos.\n3\nMi POS · Varias cajas\n21\nImportante: deja la principal encendida mientras el local esté abierto. Si se apaga o se\ncorta la red, las demás siguen con la venta básica (página siguiente).\n', 'CONFIGURACIÓN · CAJAS\nSi se cae la Caja 1 o la red\nUna caja adicional sigue vendiendo sola. No tienes que hacer nada: aparece un aviso arriba\ncon las ventas por enviar y, al volver la conexión, se envían solas.\nPuedes\n• Vender por unidad, por peso y packs\n• Cobrar en efectivo, tarjeta o transferencia\n• Imprimir el comprobante\n• Abrir y cerrar el turno\n• Ingresar como cajero\n• Cerrar y volver a abrir el programa\nQueda apagado, y por qué\n• Fiado, mesas, descuento y propina:\n   los lleva la Caja 1 para todas las cajas\n• Producto común y envases\n• Movimientos de caja: anótalos en papel\n• Administrador: su PIN solo lo revisa la\n   Caja 1 y no se guarda en otra caja\nCerrar el turno con ventas por enviar\nSe puede. Antes de contar, Mi POS avisa cuántas ventas y por cuánta plata faltan por enviar.\nCuenta todo el efectivo del cajón, también el de esas ventas. La diferencia aparece cuando\nvuelve la Caja 1. Esas ventas quedan en el turno que cerraste, no en el siguiente.\nSi se cierra el programa o se corta la luz\nLo cobrado no se pierde. Abre Mi POS e ingresa como cajero: sigues vendiendo sin la Caja 1.\nLo que estaba sin cobrar no se guarda: Mi POS te avisa qué había para marcarlo de nuevo.\nLa primera vez, la caja necesita conectarse a la Caja 1 para copiar los productos.\nCuando vuelve la conexión\nLas ventas y los turnos llegan solos, en orden y una sola vez. Tu sesión sigue abierta.\nSi algo cambió mientras tanto (un producto borrado, por ejemplo), la venta igual queda y el\naviso de arriba te cuenta qué revisar. Si la licencia venció, se avisa ahí, no en plena venta.\nAntes de que pase\nTen al menos un usuario cajero: es quien puede ingresar sin la Caja 1. Los precios y el stock\nson los de la última copia, y su hora aparece en el aviso.\nMi POS · Si se cae la Caja 1\n22\nSi se corta la luz en la Caja 1\nCada venta cobrada queda escrita en el disco antes de darse por cobrada. Lo mismo fiados, abonos, \ndevoluciones, anulaciones, movimientos y cierres de turno.\nCuando vuelva la luz, abre Mi POS y sigue: el ticket sin cobrar también está ahí. Si se cortó justo mientras \ncobrabas, mira en Reportes si la venta quedó antes de cobrarla de nuevo.\nSi los cajeros usan PIN\nSin la Caja 1 se entra sin PIN, para no dejar de vender, y queda en Reportes › Borrados. Al volver, un aviso \npide el PIN; hasta escribirlo se sigue vendiendo y las ventas esperan guardadas.\n', 'CONFIGURACIÓN · IMPRESORA\nImpresora y comprobantes (2 de 3)\nPestaña Impresora\n¿No imprime? Revisa que la impresora esté encendida, con papel y elegida en Windows.\nLa venta queda guardada igual: el comprobante se puede volver a sacar.\nElige «Impresora de Windows» si no\nsabes cuál es la tuya: es la opción\nrecomendada.\n1\nSi tienes impresora térmica de rollo,\nelige el ancho de papel: 80 o 58 mm,\nsegún tu rollo.\n2\nHaz una venta de prueba y revisa que el\ncomprobante salga completo y legible.\n3\nEl comprobante lleva tu local, el detalle, el\ntotal y cómo pagaron.\n✓\nEl descuento y la propina se ven como\nlíneas aparte.\n✓\nTambién puedes guardar el comprobante\ncomo PDF o enviarlo por correo si lo\nconfiguras.\n✓\nMi POS · Impresora\nAlmacén Don Pedro\nRUT 76.123.456-0 · Los Aromos 123\nComprobante de venta\nNo válido como boleta tributaria\n24-12-2026 18:32\n2 x Bebida 1,5 L\n$3.980\nPan amasado 0,417 kg\n$830\nSubtotal\n$4.810\nDescuento 10%\n-$481\nTOTAL\n$4.330\nEfectivo · Recibido $5.000\nVuelto $670\n¡Gracias por su compra!\nComprobante de ejemplo.\n23\nTu logo en el comprobante y en la cabecera\nEn Configuración, Elegir imagen: el logo se guarda dentro de Mi POS, sale arriba del comprobante\nimpreso y guardado, y en la cabecera junto al nombre. Sin logo, todo queda como siempre.\nAbrir el cajón de dinero al cobrar (opcional)\nSi tienes un cajón enchufado a la impresora térmica de boletas, Mi POS puede abrirlo\nsolo cuando cobras en efectivo. Viene apagado.\n1) Configuración › Impresora: enciende Abrir el cajón al cobrar en efectivo.\n2) Toca Probar cajón. 3) Si se abre, toca Guardar cambios. Hazlo en cada caja.\nCon tarjeta, transferencia o fiado no se abre. Si falla, la venta se cobra igual y el error\nqueda en Licencia › Registro de errores. No funciona con impresoras de hoja o de PDF.\n', 'CONFIGURACIÓN · LICENCIA Y RESPALDOS\nLicencia y respaldos (3 de 3)\nPestaña Licencia\nSi la licencia vence o no es válida, la app\nabre en solo lectura: puedes ver tus\ndatos, pero no vender. Carga una licencia\nvigente y sigues donde estabas.\nRespaldos automáticos\nTu red de seguridad\nDatos en tu computador + respaldo\ndiario + exportar CSV cuando quieras.\nActualizar el programa nunca borra tus\nventas.\nPega el código de licencia que te\nenviaron, o carga el archivo de licencia.\n1\nMi POS lo verifica y te dice de qué tipo es\n—por ejemplo, cuántas cajas incluye—\nantes de guardarlo.\n2\nSi es válido, queda activo al instante.\n3\nMi POS respalda solo, todos los días,\nincluidas las fotos de productos.\n✓\nPara volver a un respaldo anterior:\nConfiguración → Licencia → Respaldos.\n✓\nRestaurar es solo de administrador y con\nel turno cerrado, para no pisar ventas del\ndía.\n✓\nAntes de restaurar, mira la fecha: volver\natrás reemplaza los datos actuales por los\nde ese día.\n✓\nMi POS · Licencia\n24\nRespaldo externo: una copia fuera de este computador\nEn Configuración › Licencia › Respaldo externo, un administrador elige un pendrive o la carpeta de \nGoogle Drive u OneDrive de este equipo, cuándo copiar (al cerrar turno, cada ciertas horas o ambos) y \ncuántas copias guardar. Se configura solo en la Caja 1.\nSe copian ventas, configuración, licencia, logo y fotos. Mi POS no sube nada a internet: solo escribe en esa \ncarpeta. La copia lleva datos de clientes y claves del local: guárdala bien.\nSi sacan el pendrive o la copia falla, sale una franja amarilla con la fecha del último respaldo bueno. \nPuedes seguir vendiendo; al volver el pendrive se copia solo.\nVolver a una copia externa\nEn el mismo computador: cierra el turno, busca en Respaldos la copia que dice «Externo» y toca \nRestaurar.\nEn un computador nuevo: 1) Instala Mi POS, ábrelo, crea el administrador y ciérralo sin abrir turno.\n2) En el pendrive entra a «Respaldo Mi POS» y a la carpeta con la fecha más nueva. Copia config.json, \nlicencia.json y el logo (si hay) a la carpeta MiPOS de tu usuario de Windows, reemplazando los que estén.\n3) Abre Mi POS como administrador y en Respaldos toca Elegir otro archivo de respaldo: elige \ncerveceria.db de esa misma carpeta, sin moverlo de ahí, para que vuelvan también las fotos.\n4) Cierra y abre Mi POS y entra con tu PIN de siempre. Si envías comprobantes por correo, escribe otra vez \nsu contraseña.\nRegistro de errores\nSi algo falla, queda anotado con fecha y hora en errores.log, dentro de MiPOS. No guarda PIN, claves ni \ndatos de clientes, no crece sin límite y no se envía a nadie. Está en Configuración › Licencia › Registro de \nerrores.\n', 'OPCIONAL · BOLETA ELECTRÓNICA\nBoleta electrónica, solo si la necesitas\nMi POS vende completo sin boleta electrónica, con su comprobante de venta. Si tu\nlocal emite boletas al SII, eso se deja configurado por ti.\nConfiguración → Boleta electrónica\n🔒\nBloqueado\nEsta configuración la hace el soporte de Mi POS.\nAntes de pedirla\nEn Configuración → Boleta electrónica\nverás la pestaña con un candado 🔒.\n1\nAhí dice: «Bloqueado. Esta\nconfiguración la hace el soporte de Mi\nPOS». No tienes que escribir claves ni\ndatos raros.\n2\nSi quieres emitir boletas, avisa a soporte\ny se deja funcionando en tu caja.\n3\nMientras tanto, el comprobante de venta\nsigue saliendo igual en cada cobro.\n4\nConfirma con tu contador qué\nnecesitas según tu rubro.\n✓\nTen a mano los datos de tu negocio:\nnombre, RUT, dirección y teléfono en\nla pestaña Negocio.\n✓\nSi no estás seguro, déjala como está:\nvender no depende de la boleta.\n✓\nMi POS · Boleta electrónica\n25\n', 'AYUDA\nSi algo sale mal\nLo que pasa\nQué revisar\n«Sin conexión» en una caja\nadicional\nNo puedo cobrar\n¿Abriste el turno? Sin turno abierto no se cobra.\nOlvidé el PIN de un\nadministrador\nOtro administrador lo cambia en Usuarios. El cajero no usa\nPIN: entra tocando su nombre.\nWindows avisa al instalar\nMás información → Ejecutar de todas formas. Es normal\nla primera vez.\nLa app abre en solo lectura\nLa licencia venció o no es válida. Carga una vigente en\nConfiguración → Licencia. Tus datos siguen ahí.\nMe equivoqué en una venta\nUn administrador la anula o devuelve parte desde\nReportes.\nNo veo el stock\nRevisa Configuración → Venta → Usar inventario y la\npestaña Productos.\nEl lector no reconoce un código\nCambié algo en Configuración y\nno se aplicó\nRevisa el aviso de cambios sin guardar y toca Guardar\ncambios.\nNo imprime el comprobante\nImpresora encendida, con papel y elegida en\nConfiguración → Impresora. La venta queda guardada\nigual.\nTu plata y tus datos están a salvo.\nMi POS respalda todos los días y tus datos viven en tu computador, no en una nube ajena.\nActualizar el programa nunca borra tus ventas.\n🌸\nMi POS — hecho para locales de barrio, restoranes y cafeterías.\n© 2026 Sofia Menzel · Todos los derechos reservados · Uso con licencia comercial\nMi POS · Ayuda\nSigue vendiendo. Mira que la caja principal esté encendida\ny ambas en la misma red WiFi (página 22).\n26\nCrea el producto, ponle código corto en su ficha y búscalo\ncomo #hue; o usa Producto común por esta vez.\n']

def _dir_manual():
    """assets/manual junto a la app, en desarrollo y en el paquete."""
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(raiz, "assets", "manual")


def _dir_cache():
    """Carpeta de datos del usuario donde se extrae el manual."""
    return os.environ.get(
        "MIPOS_MANUAL_CACHE",
        os.path.join(os.path.expanduser("~"), "MiPOS", "manual-ayuda"))


def materializar_manual(destino=None):
    """Extrae las páginas desde manual.b64 si faltan. Devuelve la carpeta.

    El repo guarda el manual como texto base64 (manual.b64: un zip con las
    25 páginas WebP y el PDF) porque la vía de subida no acepta binarios.
    Al abrir Ayuda se extrae a la carpeta de datos del usuario; un marcador
    con la huella del .b64 evita re-extraer y detecta manuales nuevos.
    Lanza OSError/ValueError con mensaje claro si no se puede.
    """
    destino = destino or _dir_cache()
    b64_path = os.path.join(_dir_manual(), "manual.b64")
    # Si los binarios ya viajan junto a la app, no hay nada que extraer.
    if os.path.exists(os.path.join(_dir_manual(), "pagina-01.webp")):
        return _dir_manual()
    if not os.path.exists(b64_path):
        raise FileNotFoundError(
            "Falta el archivo del manual (assets/manual/manual.b64). "
            "Actualiza Mi POS o pide ayuda a soporte.")
    datos_b64 = open(b64_path, "rb").read()
    huella = hashlib.sha256(datos_b64).hexdigest()
    marcador = os.path.join(destino, ".huella")
    if (os.path.exists(os.path.join(destino, "pagina-01.webp"))
            and os.path.exists(marcador)
            and open(marcador).read().strip() == huella):
        return destino
    try:
        crudo = base64.b64decode(datos_b64, validate=False)
        with zipfile.ZipFile(io.BytesIO(crudo)) as z:
            nombres = [n for n in z.namelist()
                       if n.startswith("pagina-") or n == "manual-mi-pos.pdf"]
            if len(nombres) != TOTAL_PAGINAS + 1:
                raise ValueError("manual incompleto")
            os.makedirs(destino, exist_ok=True)
            for nombre in nombres:
                with open(os.path.join(destino, os.path.basename(nombre)), "wb") as f:
                    f.write(z.read(nombre))
    except Exception as exc:
        raise ValueError(
            "No se pudo preparar el manual. Actualiza Mi POS o pide "
            f"ayuda a soporte. ({exc})") from exc
    with open(marcador, "w") as f:
        f.write(huella)
    return destino


def ruta_pagina(numero, destino=None):
    return os.path.join(materializar_manual(destino), f"pagina-{numero:02d}.webp")


def ruta_pdf(destino=None):
    return os.path.join(materializar_manual(destino), "manual-mi-pos.pdf")


def _normalizar(texto):
    """Minúsculas sin tildes, para buscar «telefono» y encontrar «teléfono»."""
    sin_tildes = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in sin_tildes if not unicodedata.combining(c)).lower()


def buscar_paginas(consulta):
    """Entradas del índice cuyo tema o página contiene la consulta."""
    q = _normalizar(consulta).strip()
    if not q:
        return list(INDICE)
    return [(tema, pag) for tema, pag in INDICE
            if q in _normalizar(tema)
            or q in _normalizar(TEXTO_PAGINAS[pag - 1])]


def _abrir_pdf(e=None):
    """Abre el PDF en el visor de Windows, desde donde se imprime."""
    ruta = ruta_pdf()
    if not os.path.exists(ruta):
        return
    try:
        os.startfile(ruta)  # noqa: S606 - visor por defecto, ruta de la app
    except (AttributeError, OSError):
        webbrowser.open("file://" + os.path.abspath(ruta))


def abrir_ayuda(page, colors):
    """Visor del manual visual. Para admin y cajero; Esc lo cierra."""
    estado = {"pagina": 1, "zoom": 1.0}
    dlg = ft.AlertDialog(modal=False, bgcolor=colors["surface"])
    try:
        materializar_manual()
        error_manual = ""
    except Exception as exc:  # nunca blanco silencioso
        error_manual = str(exc)

    imagen = ft.Image(src="" if error_manual else ruta_pagina(1),
                      visible=not error_manual, width=ANCHO_BASE,
                      fit=ft.BoxFit.CONTAIN,
                      semantics_label="Página 1 del manual de Mi POS")
    etiqueta = ft.Text("", size=13, color=colors["text"])
    btn_anterior = ft.TextButton("← Anterior", icon=ft.Icons.CHEVRON_LEFT)
    btn_siguiente = ft.TextButton("Siguiente →", icon=ft.Icons.CHEVRON_RIGHT)
    etiqueta_zoom = ft.Text("", size=12.5, color=colors["secondary"])
    lista = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)

    def ir_a(pagina):
        estado["pagina"] = max(1, min(TOTAL_PAGINAS, pagina))
        pintar()

    def pintar():
        pag = estado["pagina"]
        if not error_manual:
            imagen.src = ruta_pagina(pag)
        imagen.width = int(ANCHO_BASE * estado["zoom"])
        imagen.semantics_label = f"Página {pag} del manual de Mi POS"
        etiqueta.value = f"Página {pag} de {TOTAL_PAGINAS}"
        etiqueta_zoom.value = f"{int(round(estado['zoom'] * 100))}%"
        btn_anterior.disabled = pag <= 1
        btn_siguiente.disabled = pag >= TOTAL_PAGINAS
        pintar_indice(buscador.value or "")
        page.update()

    def pintar_indice(consulta=""):
        encontradas = buscar_paginas(consulta)
        lista.controls = [
            ft.TextButton(
                f"{tema}  ·  {pag}",
                on_click=lambda e, p=pag: ir_a(p),
                style=ft.ButtonStyle(
                    color=colors["primary"],
                    bgcolor=colors.get("surface2")
                    if pag == estado["pagina"] else None,
                ),
            )
            for tema, pag in encontradas
        ] or [ft.Text("No encontré eso. Prueba con otra palabra.",
                      size=12.5, color=colors["secondary"])]

    def al_buscar(e):
        pintar_indice(e.control.value)
        page.update()

    def al_enviar_busqueda(e):
        encontradas = buscar_paginas(e.control.value)
        if encontradas:
            ir_a(encontradas[0][1])

    def zoom(delta):
        def handler(e=None):
            estado["zoom"] = max(ZOOM_MIN, min(ZOOM_MAX, estado["zoom"] + delta))
            pintar()
        return handler

    def ajustar_ancho(e=None):
        estado["zoom"] = 1.0
        pintar()

    buscador = ft.TextField(
        label="Buscar en el manual", hint_text="Ej.: fiado, turno, impresora",
        on_change=al_buscar, on_submit=al_enviar_busqueda, autofocus=True,
    )
    btn_anterior.on_click = lambda e: ir_a(estado["pagina"] - 1)
    btn_siguiente.on_click = lambda e: ir_a(estado["pagina"] + 1)

    barra = ft.Row(
        [btn_anterior, etiqueta, btn_siguiente,
         ft.Container(expand=True),
         ft.IconButton(ft.Icons.ZOOM_OUT, tooltip="Achicar", on_click=zoom(-ZOOM_PASO)),
         etiqueta_zoom,
         ft.IconButton(ft.Icons.ZOOM_IN, tooltip="Agrandar", on_click=zoom(ZOOM_PASO)),
         ft.TextButton("Ajustar al ancho", on_click=ajustar_ancho)],
        spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    aviso = ft.Text(error_manual, size=14, color=colors.get("danger", "#b00020"),
                    visible=bool(error_manual))
    visor = ft.Column(
        [aviso, ft.Row([imagen], alignment=ft.MainAxisAlignment.CENTER,
                       scroll=ft.ScrollMode.AUTO)],
        scroll=ft.ScrollMode.AUTO, expand=True,
    )
    dlg.title = ft.Text("Manual de Mi POS", color=colors["text"])
    dlg.content = ft.Row(
        [
            ft.Column([buscador, lista], width=250, spacing=8),
            ft.Column([barra, visor], expand=True, spacing=6),
        ],
        width=min(1040, max(640, (getattr(page, "width", None) or 1366) - 80)),
        height=min(600, max(360, (getattr(page, "height", None) or 768) - 180)), spacing=16,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )
    dlg.actions = [
        ft.TextButton("Abrir PDF / imprimir", icon=ft.Icons.PRINT,
                      on_click=_abrir_pdf),
        ft.TextButton("Cerrar", on_click=lambda e: _cerrar(page, dlg)),
    ]
    pintar()
    page.overlay.append(dlg)
    dlg.open = True
    page.update()
    return dlg


def _cerrar(page, dlg):
    dlg.open = False
    page.update()
