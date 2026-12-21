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
    ("Instalar Mi POS", 2),
    ("Primera vez: dejar el local listo", 3),
    ("Usuarios y PIN", 4),
    ("Vender", 5),
    ("Producto común y código desconocido", 6),
    ("Cobrar", 7),
    ("Descuentos con PIN", 8),
    ("Envases retornables", 9),
    ("Mesas y fiados", 10),
    ("Productos y stock", 11),
    ("Ver el inventario", 12),
    ("Packs y compuestos", 13),
    ("Compras", 14),
    ("Kardex, ajustes y mermas", 15),
    ("Devoluciones y anulaciones", 16),
    ("Cerrar el turno", 17),
    ("Planillas CSV", 18),
    ("Configuración: negocio y venta", 19),
    ("Varias cajas", 20),
    ("Impresora y comprobantes", 21),
    ("Licencia y respaldos", 22),
    ("Boleta electrónica (opcional)", 23),
    ("Si algo sale mal", 24),
]

TOTAL_PAGINAS = 24
ANCHO_BASE = 700          # ancho de la página al 100% (ajusta al visor)
ZOOM_MIN, ZOOM_MAX, ZOOM_PASO = 0.7, 2.0, 0.15

# Texto de cada página, solo para que el buscador salte a la correcta.
# Lo genera scripts/generar_manual_ayuda.py; no editar a mano.
TEXTO_PAGINAS = ['GUÍA PARA TU LOCAL · SIN PALABRAS TÉCNICAS\nManual\nMi\xa0POS\nVender, atender mesas, llevar fiados e inventario y\ncerrar el día, paso a paso y con dibujos de cada\npantalla.\nMi POS — Caja\nTurno abierto\n🔍 Buscar producto o pasar el lector…\nBebida 1,5 L\nPan amasado\nQueso por peso\nCafé\nHuevos x12\n2 × Bebida 1,5 L\n$3.980\nQueso · 350 g\n$3.150\nTotal\n$7.130\nCobrar · F4\nPantalla de ejemplo. Tus productos y precios serán los de tu local.\nEn este manual\nLo más importante\nTus productos y ventas quedan\nguardados en tu computador.\nActualizar o desinstalar el programa no\nborra tus datos.\nSi te pierdes, vuelve a esta página: cada\ntema parte con un dibujo de la pantalla.\nInstalar y partir por primera vez\n✓\nVender y cobrar\n✓\nDescuentos, envases, mesas y fiados\n✓\nInventario, packs, compras y kardex\n✓\nDevoluciones, cierre y reportes\n✓\nConfiguración completa y varias\ncajas\n✓\nQué hacer si algo sale mal\n✓\nMi POS · Manual completo\n1\n', 'PASO 1 · INSTALAR\nInstalar Mi POS en el computador\n¿Por qué sale ese aviso?\nMi POS es un programa nuevo y\nWindows aún no lo conoce. Es normal y\npasa solo la primera vez.\nWindows protegió tu PC\n✕\nWindows SmartScreen impidió que se\niniciara una aplicación desconocida.\nMás información\nEjecutar de todas formas\nNo ejecutar\n📁 ¿Dónde quedan mis datos?\nEn la carpeta MiPOS de tu usuario. Por\neso actualizar el programa no borra\nproductos ni ventas.\nAbre el archivo MiPOS-Setup que te\nenviaron.\n1\nSi Windows muestra un aviso azul, toca\nMás información y después Ejecutar\nde todas formas.\n2\nSigue el asistente con Siguiente. No\npide clave de administrador.\n3\nAl terminar, abre Mi POS desde el\nescritorio o el menú Inicio.\n4\nMi POS · Instalar\n2\n', 'PASO 2 · PRIMERA VEZ\nDejar el local listo en 4 pasos\nCajero\nAdministrador\nVende y ve\nproductos\n✓\n✓\nConfigura el\nlocal\n—\n✓\nVe reportes y\nanula ventas\n—\n✓\n¿Qué tipo de negocio es?\n🛒\xa0 Supermercado o almacén\n🍺\xa0 Cervecería o botillería\n🍽️\xa0 Restorán o cafetería\n✨\xa0 Otro\nRestorán y cafetería parten con mesas\nencendidas. Los demás parten en Productos.\n🎨 Cambiar los colores\nEn Configuración eliges el tema que te\nguste: Flor de lila, Pétalo, Brisa marina,\nCafé con leche, Ámbar dorado, Menta\nfresca, Noche de lilas, Verde almacén,\nNaranjo de barrio o Rojo mercado.\nCrea el administrador: tu nombre y un\nPIN de 4 a 6 números. Ese PIN es tu\nclave para entrar: no lo compartas.\n1\nResponde «¿Qué tipo de negocio es?».\nMi POS deja mesas, fiados e inventario\ncomo corresponde y elige un color. Todo\nse puede cambiar después.\n2\nEn Configuración → Negocio completa\nnombre del local, RUT, dirección y\nteléfono. Salen en los comprobantes. Ahí\ntambién eliges el logo con el botón\n«Elegir imagen».\n3\nCrea los usuarios de tu equipo en\nUsuarios.\n4\nMi POS · Primera vez\n3\n', 'EQUIPO · USUARIOS Y PERMISOS\nCada persona entra con su PIN\nUn PIN por persona. Así cada venta\nqueda a nombre de quien la hizo. No\ncompartas el PIN de administrador: con\nél se configura, se anula y se ve la plata.\nPuede…\nCajero\nAdmin.\nVender, cobrar y ver\nproductos e inventario\n✓\n✓\nAbrir y cerrar su turno,\nanotar movimientos\n✓\n✓\nCrear o editar\nproductos y precios\n—\n✓\nCompras, ajustes,\nmermas y kardex\n—\n✓\nDescuento: pedirlo /\nautorizarlo con PIN\nPide\nAutoriza\nAnular o devolver\nventas\n—\n✓\nReportes,\nconfiguración y\nrespaldos\n—\n✓\nCambiar de usuario sin cerrar la caja\nToca Cambiar usuario: aparece la pantalla de entrada. La otra persona entra con su PIN y\nlisto. Si tocas Cancelar, sigues con tu sesión tal como estaba, sin perder la venta que\nllevabas. Haz el cambio cuando entra o sale alguien del turno, para que las ventas queden\na su nombre.\nComo administrador, entra a Usuarios\ny toca crear usuario.\n1\nEscribe su nombre, elige Cajero o\nAdministrador y ponle un PIN de 4 a 6\nnúmeros.\n2\nPara cambiar un PIN olvidado o\ndesactivar a alguien que ya no trabaja,\nvuelve a Usuarios y edítalo ahí.\n3\nMi POS · Usuarios\n4\n', 'DÍA A DÍA · VENDER\nVender es buscar, tocar y cobrar\n⌨️ Atajos de teclado\nF2 buscar \xa0 F4 cobrar \xa0 Esc cerrar\nCon una ventana abierta, los atajos no se\ncruzan: primero cierras con Esc.\n⚖️ Productos por peso\nEscribe los gramos, por ejemplo 350.\nTambién acepta kilos con coma: 0,350.\nMi POS calcula el precio solo.\n¿Te equivocaste en una venta? Un administrador puede anular la venta completa o\ndevolver parte de ella desde Reportes. Nada se borra sin dejar registro.\n👤 Cambiar de usuario\nAl tocar Cambiar usuario aparece la pantalla de entrada con botón Cancelar: si cancelas,\nsigues con tu sesión tal como estaba. Solo cambia cuando la otra persona entra con su\nPIN.\nAbre el turno con el fondo de caja: la plata con la que partes el día.\n1\nBusca el producto por nombre o código, o pásalo por el lector de barras. Tócalo para\nagregarlo.\n2\nToca Cobrar y elige cómo pagan.\n3\nEntrega el comprobante si lo piden.\n4\nMi POS · Vender\n5\n', 'DÍA A DÍA · CASOS ESPECIALES\nProducto común y código desconocido\nProducto común: lo que no está\nen la lista\n¿Vendes algo que no creaste como\nproducto? Toca Producto común,\nescribe qué es y su precio, y se suma a la\nventa.\nPasaste un código que Mi POS\nno conoce\nCrear productos es de administrador. Si eres\ncajero, pide que te lo creen o usa Producto\ncomún por esta vez.\nCaja\nTurno abierto\nBuscar producto…\nProducto común\nDevolver envases\nProducto común · «Arreglo de la vecina»\n$2.500\nTotal\n$2.500\nPor peso, con o sin balanza: al tocar un producto por peso, escribe los gramos (350) o\nkilos con coma (0,350). El precio se calcula solo según el precio por kilo.\nSirve para el producto ocasional, sin\ncrear ficha.\n✓\nNo descuenta inventario, porque no\nes un producto de tu lista.\n✓\nSi lo vendes seguido, mejor créalo en\nProductos: así controlas precio y\nstock.\n✓\nMi POS avisa que ese código no\nexiste y ofrece «Crear producto\ncon este código».\n1\nCompleta nombre y precio (y stock\nsi llevas inventario) y guarda.\n2\nEl producto queda creado y\nagregado a la venta. La próxima\nvez, el lector lo reconoce solo.\n3\nMi POS · Casos al vender\n6\n', 'DÍA A DÍA · COBRAR\nCómo puede pagar tu cliente\nCobrar\n$7.130\n💵 Efectivo\n💳 Tarjeta\n📲 Transferencia\n📒 Fiado\n🧩 Mixto\n¿Con cuánto paga? \xa0$10.000\nVuelto\n$2.870\nConfirmar cobro\nPago mixto: una parte en efectivo y otra con tarjeta,\npor ejemplo.\n🪙 Redondeo en efectivo\nEs el redondeo legal, automático:\nTermina en\nQué pasa\n1 a 5\nBaja a la decena\n6 a 9\nSube a la decena\nEjemplo: $7.133 se cobra $7.130; $7.137 se\ncobra $7.140.\n🙏 Propina (restorán y cafetería)\nViene apagada. Actívala en\nConfiguración → Venta → «Permitir\npropina». Al cobrar sugiere el 10% y se\npuede cambiar o quitar. La propina no\ncuenta como venta: en Reportes se ve\naparte, como «Propinas».\nMi POS · Cobrar\n7\n', 'DÍA A DÍA · DESCUENTOS\nDescuento con PIN de administrador\nReglas simples: el descuento nunca\npuede ser igual o mayor que el total, y\nqueda registrado quién lo autorizó. El\ndepósito de envases no se descuenta: el\ndescuento es solo sobre los productos.\nDescuento\nVenta $12.000\nPorcentaje · 10%\nMonto fijo\nMotivo: cliente frecuente\nPIN de administrador: ••••\nSubtotal\n$12.000\nDescuento 10%\n−$1.200\nA cobrar\n$10.800\nAplicar\nPantalla de ejemplo. En el comprobante y en Reportes\nel descuento se ve como línea aparte.\nArma la venta normal y toca Descuento\nantes de cobrar.\n1\nElige porcentaje (por ejemplo 10%) o\nmonto fijo (por ejemplo $1.000) y\nescribe el motivo si quieres dejarlo\nanotado.\n2\nSi eres cajero, Mi POS pide el PIN de un\nadministrador en el momento. Sin ese\nPIN, el descuento no se aplica.\n3\nCobra como siempre: el total ya viene\ncon el descuento, también si pagan\nfiado o mixto.\n4\nMi POS · Descuentos\n8\n', 'BOTILLERÍA Y ALMACÉN · ENVASES\nEnvases retornables, sin enredos\nEl depósito es la plata que dejas por la botella y recuperas al devolverla. Mi POS lo\nlleva aparte: no es venta ni ganancia.\nPrepararlo (una sola vez)\nAl vender\nCuando devuelve envases\nDevolver envases\nBotella 1 L × 3\n$900\nAbono a esta compra\nEfectivo\nSi anulas una venta con envases, los depósitos se revierten solos. Y si devuelves un\nproducto con envase, el depósito se devuelve aparte con Devolver envases, para que\nquede claro.\nEn Configuración, crea los tipos de\nenvase con su depósito: por ejemplo\n«Botella 1 L · $300».\n1\nEn Productos, marca qué producto lleva\nqué envase.\n2\nSi el cliente no trae envase, se le cobra el\ndepósito junto con el producto.\n✓\nSi trae el envase, márcalo en la venta y no\nse le cobra depósito.\n✓\nPuede traer algunos y deber otros: se\ncobra solo la diferencia.\n✓\nToca Devolver envases en la caja.\n1\nElige el tipo y cuántos trae.\n2\nDevuélvele la plata en efectivo (sale del\nturno) o úsala como abono a su compra\nde ahora.\n3\nMi POS · Envases\n9\n', 'RESTORÁN Y FIADOS\nMesas con su cuenta, fiados sin cuaderno\n🍽️ Mesas\nMesa 1\nLibre\nMesa 2\n$18.400\nMesa 3\nLibre\nMesa 4\n$6.900\nMesa 5\nLibre\nMesa 6\n$24.100\n📒 Fiados\nFiados\nDon Pedro\n$12.500\nVecina Marta\n$4.300\nDon Jorge\nAl día ✓\nRegistrar abono\nActiva Atender mesas en Configuración →\nVenta.\n✓\nCada mesa tiene su cuenta: tócala para\nabrirla o seguir agregando.\n✓\nDividir cuenta: por lo que consumió cada\nuno o por monto entre varios.\n✓\nAl cobrar, elige Fiado y el cliente. La deuda\nqueda anotada.\n✓\nEn la pestaña Fiados ves quién debe y\nregistras abonos, parciales o totales.\n✓\nSi tu local no fía, apaga Permitir fiados en\nConfiguración → Venta.\n✓\nMi POS · Mesas y fiados\n10\n', 'PRODUCTOS E INVENTARIO\nTus productos, precios y stock\n⚠️ Aviso de stock bajo\nAl entrar como administrador, Mi POS\navisa una vez si hay productos\nquedándose sin stock, con sus nombres.\nAsí no te quedas sin producto sin darte\ncuenta.\nProductos\n+ Nuevo\n🥤 Bebida 1,5 L\n$1.990 · 24\n🍞 Pan amasado\n$350 · 60\n🧀 Queso por peso\n$8.990/kg\n☕ Café\nquedan 3 ⚠️\n🏷️ Etiquetas\n🏷️ Etiquetas con precio\nEn Productos, botón Etiquetas: elige los\nproductos y la plantilla, y se genera un\nPDF listo para imprimir y pegar en el\nestante.\nEn Productos creas y editas: nombre,\nprecio, costo, código de barras, foto y\nstock mínimo.\n✓\nCompras registra lo que entra y actualiza\nel costo promedio solo.\n✓\nCada producto puede llevar foto,\ncategoría, código de barras y, si\ncorresponde, envase retornable.\n✓\nSi no llevas inventario, apágalo en\nConfiguración → Venta. Tus datos no se\nborran.\n✓\nEn la página siguiente: cómo ver el\ninventario paso a paso.\n✓\nMi POS · Productos\n11\n', 'PRODUCTOS · VER EL INVENTARIO\nCómo ver cuánto stock te queda\nProductos — tu inventario\nBuscar…\nBebida 1,5 L\n$1.990 · quedan 24\nPan amasado\n$350 · quedan 60\nQueso por peso\n$8.990/kg · quedan 4,2 kg\nCafé\nquedan 3 · stock bajo\nHuevos x12\nAGOTADO\nStock bajo y agotado\nCada producto tiene un stock mínimo\nque tú defines. Al llegar a ese número,\nMi POS lo marca y avisa al administrador\nal entrar. En cero se marca AGOTADO.\nEl stock se mueve solo\nVender resta, registrar una compra\nsuma, y una devolución puede volver al\nstock. No tienes que contar a mano cada\ndía: revisa la lista y usa la lista de\ncompras para pedir lo que falta.\n¿No ves el stock? Puede que el inventario esté apagado en Configuración → Venta →\nUsar inventario. Al encenderlo vuelve a verse tal como estaba: apagarlo nunca borra tus\ndatos.\nToca la pestaña Productos. Esa lista es tu inventario: cada fila muestra el producto, su\nprecio y cuánto queda.\n1\nBusca por nombre o código de barras en el buscador de arriba para encontrar uno\nrápido.\n2\nLee el número junto al precio: «$1.990 · 24» significa que quedan 24 unidades. En\nproductos por peso verás los kilos que quedan.\n3\nMi POS · Inventario\n12\n', 'PRODUCTOS · PACKS\nPacks y productos compuestos\nUn pack se vende como un solo producto, pero descuenta sus componentes del\ninventario. Ejemplo: «Promo completo + bebida» descuenta 1 pan, 1 vienesa y 1\nbebida.\nOjo: el pack no tiene stock propio; su\ndisponibilidad depende de los\ncomponentes. Si se acaba un\ncomponente, no se puede armar el pack.\nEditar producto · Es pack\nPromo completo + bebida · $3.990\nPan de completo\n× 1\nVienesa\n× 1\nBebida lata\n× 1\nAgregar componente\nSirve también para combos, cajas surtidas o platos\narmados con ingredientes que llevas en inventario.\nEn Productos, crea el producto y marca\n«Es pack».\n1\nPonle su precio de venta, como a\ncualquier producto.\n2\nAgrega los componentes y cuántas\nunidades de cada uno lleva.\n3\nGuarda. En la caja se vende tocándolo,\nigual que los demás.\n4\nMi POS · Packs\n13\n', 'INVENTARIO · COMPRAS\nRegistrar lo que entra al local\nSi el costo que escribes es igual o mayor\nque el precio de venta, Mi POS avisa.\nRevisa: puede ser un error de tipeo o que\ntoca subir el precio.\nNueva compra\nProveedor (opcional): Distribuidora Sur\nBebida 1,5 L × 24\ncosto $1.200\nCafé × 10\ncosto $3.500\nTotal compra\n$63.800\nGuardar compra\n¿Te equivocaste en una compra?\nUn administrador puede anularla,\nsiempre que el stock de esos productos\ntodavía alcance para descontarla. Si ya\nvendiste parte, primero ajusta el stock.\nComo administrador, entra a Compras y\ncrea una compra nueva.\n1\nAgrega cada producto con su cantidad y\nel costo que pagaste. Proveedor y\ndocumento son opcionales, pero ayudan\na ordenar.\n2\nGuarda: el stock sube solo y el costo\npromedio se actualiza.\n3\nMi POS · Compras\n14\n', 'INVENTARIO · KARDEX Y AJUSTES\nKardex: la historia de cada producto\nEl kardex es el historial de movimientos de un producto: cada entrada y salida con\nsu fecha y el saldo que quedó. Sirve para responder «¿por qué quedan 3 si compré\n24?».\nKardex · Bebida 1,5 L\nFecha\nMovimiento\nEntra\nSale\nQuedan\n02-12\nCompra\n+24\n24\n03-12\nVentas del día\n−9\n15\n04-12\nMerma · se quebró una\n−1\n14\n05-12\nAjuste · conteo físico\n−2\n12\nAjuste de stock\nContaste el estante y no coincide con el\nsistema: un administrador registra un\najuste con la cantidad correcta y el\nmotivo. Queda en el kardex, nada se\nborra en silencio.\nMermas\nLo que se pierde sin venderse —se\nquebró, venció, se echó a perder— se\nregistra como merma con su motivo. Así\ntu ganancia real no se infla y sabes\ncuánto pierdes.\nMi POS · Kardex\n15\n', 'DÍA A DÍA · DEVOLUCIONES\nDevolver parte de una venta, o anularla\nDevolución parcial\nDevolver de la venta #128\nBebida 1,5 L × 2\ndevolver 1\nPan amasado × 4\ndevolver 0\n✓ Vuelve al stock\nA devolver\n$1.990\nConfirmar devolución\nAnular la venta completa\nSi la venta entera estuvo mal, un\nadministrador la anula desde Reportes.\nSe revierte todo, incluidos envases y\nfiado, y queda el registro de quién la\nanuló.\nComo administrador y con el turno\nabierto, busca la venta en Reportes y\ntoca Devolver.\n1\nMarca qué productos vuelven y cuántos\n(en productos por peso, los gramos).\n2\nElige si el producto vuelve al stock o no\n—por ejemplo, si volvió abierto, no\nvuelve—.\n3\nConfirma: la plata sale del turno actual y\nqueda registrada la devolución.\n4\nSi la venta era fiada, primero baja la deuda\ndel cliente.\n✓\nSi tenía descuento, se devuelve lo que\nrealmente pagó por eso.\n✓\nUna venta con devoluciones ya no se anula\ncompleta: se sigue devolviendo por partes.\n✓\nMi POS · Devoluciones\n16\n', 'FIN DEL DÍA\nCerrar el turno y ver cómo te fue\n🌙 Cierre del turno\n💸 Movimientos de caja\nLa plata que entra o sale y no es una\nventa —pagar al repartidor, retirar para\nel banco— se anota con Movimiento de\ncaja. Así el cierre cuadra.\nCierre de turno\nEfectivo esperado\n$86.400\nEfectivo contado\n$86.400\nDiferencia\n$0 ✓\nTarjeta (aparte)\n$54.200\n📊 Reportes\nVentas, ganancia, margen, productos\nmás vendidos, propinas e historial de\nturnos. Solo el administrador los ve.\nPuedes exportarlos a CSV (planilla) o PDF\npara tu contador.\n🛟 Respaldos automáticos\nMi POS respalda solo, todos los días.\nPara volver a un respaldo anterior:\nConfiguración → Licencia →\nRespaldos, como administrador y con el\nturno cerrado.\nToca Cerrar turno.\n1\nCuenta el efectivo y escribe cuánto hay.\nMi POS no te muestra lo esperado antes,\npara que el conteo sea honesto.\n2\nAl cerrar ves esperado, contado y\ndiferencia. La tarjeta va aparte.\n3\nMi POS · Cierre y reportes\n17\n', 'DATOS · PLANILLAS CSV\nImportar y exportar en CSV\nUn CSV es una planilla simple que abre Excel o Google Sheets. Sirve para cargar\nmuchos productos de una vez y para sacar tus datos.\nImportar productos\nSi el inventario está apagado, las columnas de\nstock se ignoran. Tus fotos de producto no se\npierden al importar.\nExportar\nGuarda los archivos donde quieras: son\ntuyos y sirven de respaldo extra para tu\ncontador.\nAntes de importar algo grande: Mi POS respalda todos los días, pero un CSV con precios\nmalos se aplica a muchos productos a la vez. Revisa la planilla con calma y prueba primero\ncon pocas filas.\nExporta primero tu lista actual: ese\narchivo es la plantilla con las\ncolumnas correctas.\n1\nCompleta o corrige filas en la\nplanilla: nombre, precio, costo,\ncódigo, stock.\n2\nEn Productos, importa el archivo.\nRevisa el resumen antes de\nconfirmar.\n3\nProductos: tu lista completa con\nprecios y stock.\n✓\nReportes: ventas del período, con\ndevoluciones como filas negativas en\nsu fecha.\n✓\nLista de compras: lo que está bajo el\nstock mínimo, para pedir al\nproveedor.\n✓\nMi POS · CSV\n18\n', 'CONFIGURACIÓN · NEGOCIO Y VENTA\nConfiguración, pestaña por pestaña (1 de 3)\nSolo el administrador entra a Configuración. Guarda los cambios y pruébalos en una venta de\nejemplo.\nPestaña Negocio\nPestaña Venta\nRegla de oro: apagar una función la esconde, no borra su historia. Puedes volver a\nencenderla cuando quieras y todo sigue ahí.\nNombre del local, RUT, dirección y\nteléfono: salen en los\ncomprobantes.\n✓\nLogo: botón «Elegir imagen» para\nponer el de tu local.\n✓\nTipo de negocio: el que elegiste al\npartir; define qué funciones parten\nencendidas.\n✓\nTema visual: los 10 colores —Flor de\nlila, Pétalo, Brisa marina, Café con\nleche, Ámbar dorado, Menta fresca,\nNoche de lilas, Verde almacén,\nNaranjo de barrio y Rojo mercado—.\n✓\nAtender mesas: enciende la vista de\nmesas (restorán y cafetería).\n✓\nPermitir fiados: si tu local no fía,\napágalo y desaparece la opción.\n✓\nPermitir propina: sugiere 10% al\ncobrar; se puede cambiar o quitar.\n✓\nUsar inventario: apagado, no se\nmuestra ni se mueve el stock; tus\ndatos quedan guardados.\n✓\nEnvases retornables: tipos de\nenvase y su depósito.\n✓\nMi POS · Configuración\n19\n', 'CONFIGURACIÓN · CAJAS\n¿Segunda caja? Se conecta a la primera\nLa primera caja es la principal y guarda los datos. Las demás se conectan a ella\npor la red del local, sin cables raros: solo necesitan estar en la misma WiFi.\nMi POS\nCaja principal (PC)\nGuarda productos y ventas\n⇄\nMi POS\nCaja 2 (PC)\nVende conectada a la principal\n⇄\nMi POS\nCaja 3 (PC)\nVende conectada a la principal\nLas tres cajas son computadores (PC) del local, conectados por la misma red WiFi.\nImportante: si la caja principal se apaga, las demás esperan y no venden por su cuenta.\nDeja la principal encendida mientras el local esté abierto.\n🔑 Licencia\nEn Configuración → Licencia puedes pegar el código que te enviaron o cargar el archivo\nde licencia. Mi POS verifica si es válida y te dice de qué tipo es antes de guardarla.\nEn el PC nuevo entra a Configuración → Cajas y elige «Una caja adicional». En el\nprincipal, la misma pestaña muestra su dirección y clave.\n1\nEscribe la dirección y la clave que muestra la caja principal.\n2\nListo: vende igual que la principal, con los mismos productos.\n3\nMi POS · Varias cajas\n20\n', 'CONFIGURACIÓN · IMPRESORA\nImpresora y comprobantes (2 de 3)\nPestaña Impresora\nALMACÉN DON PEDRO\nCOMPROBANTE DE VENTA\n2 × Bebida 1,5 L\n$3.980\nDepósito envases\n$600\nTotal\n$4.580\nEfectivo · Vuelto $420\n¡Gracias por su compra!\nComprobante de ejemplo.\n¿No imprime? Revisa que la impresora esté encendida, con papel y elegida en Windows.\nLa venta queda guardada igual: el comprobante se puede volver a sacar.\nElige «Impresora de Windows» si no\nsabes cuál es la tuya: es la opción\nrecomendada.\n1\nSi tienes impresora térmica de rollo,\nelige el ancho de papel: 80 o 58 mm,\nsegún tu rollo.\n2\nHaz una venta de prueba y revisa que el\ncomprobante salga completo y legible.\n3\nEl comprobante lleva tu local, el detalle, el\ntotal y cómo pagaron.\n✓\nDescuentos, propina y depósito de\nenvases se ven como líneas aparte.\n✓\nTambién puedes guardar el comprobante\ncomo PDF o enviarlo por correo si lo\nconfiguras.\n✓\nMi POS · Impresora\n21\n', 'CONFIGURACIÓN · LICENCIA Y RESPALDOS\nLicencia y respaldos (3 de 3)\nPestaña Licencia\nSi la licencia vence o no es válida, la app\nabre en solo lectura: puedes ver tus\ndatos, pero no vender. Carga una licencia\nvigente y sigues donde estabas.\nRespaldos automáticos\nTu red de seguridad\nDatos en tu computador + respaldo\ndiario + exportar CSV cuando quieras.\nActualizar el programa nunca borra tus\nventas.\nPega el código de licencia que te\nenviaron, o carga el archivo de licencia.\n1\nMi POS lo verifica y te dice de qué tipo es\n—por ejemplo, cuántas cajas incluye—\nantes de guardarlo.\n2\nSi es válido, queda activo al instante.\n3\nMi POS respalda solo, todos los días,\nincluidas las fotos de productos.\n✓\nPara volver a un respaldo anterior:\nConfiguración → Licencia → Respaldos.\n✓\nRestaurar es solo de administrador y con\nel turno cerrado, para no pisar ventas del\ndía.\n✓\nAntes de restaurar, mira la fecha: volver\natrás reemplaza los datos actuales por los\nde ese día.\n✓\nMi POS · Licencia\n22\n', 'OPCIONAL · BOLETA ELECTRÓNICA\nBoleta electrónica, solo si la necesitas\nMi POS vende completo sin boleta electrónica, con su comprobante de venta. La\npestaña Boleta es para cuando tu local emite boletas al SII mediante un proveedor.\nAntes de encenderla\nConfiguración → Boleta\nClave del proveedor: ••••••••\nSimulación\nProducción\nDocumento simulado — sin valor tributario.\nContrata el servicio con el proveedor y\nconsigue tu clave (API key).\n1\nEn Configuración → Boleta, pega la\nclave y elige el ambiente: simulación\npara probar, producción para emitir de\nverdad.\n2\nCompleta los datos de tu negocio en la\npestaña Negocio: sin RUT y giro\ncorrectos, la boleta no sale.\n3\nPrueba primero en simulación. Esos\ndocumentos dicen «sin valor tributario»\ny no sirven como boleta real.\n4\nConfirma con tu contador qué\nnecesitas según tu rubro.\n✓\nLas devoluciones generan su nota de\ncrédito correspondiente.\n✓\nSi no estás seguro, déjala apagada:\nel comprobante de venta sigue\nfuncionando igual.\n✓\nMi POS · Boleta electrónica\n23\n', 'AYUDA\nSi algo sale mal\nLo que pasa\nQué revisar\n«Sin conexión» en una caja\nadicional\nQue la caja principal esté encendida y ambas en la misma\nred WiFi.\nNo puedo cobrar\n¿Abriste el turno? Sin turno abierto no se cobra.\nOlvidé el PIN de un cajero\nEl administrador lo cambia en Usuarios.\nWindows avisa al instalar\nMás información → Ejecutar de todas formas. Es normal\nla primera vez.\nLa app abre en solo lectura\nLa licencia venció o no es válida. Carga una vigente en\nConfiguración → Licencia. Tus datos siguen ahí.\nMe equivoqué en una venta\nUn administrador la anula o devuelve parte desde\nReportes.\nNo veo el stock\nRevisa Configuración → Venta → Usar inventario y la\npestaña Productos.\nEl lector no reconoce un código\nCrea el producto con ese código o usa Producto común por\nesta vez.\nNo imprime el comprobante\nImpresora encendida, con papel y elegida en\nConfiguración → Impresora. La venta queda guardada\nigual.\nTu plata y tus datos están a salvo.\nMi POS respalda todos los días y tus datos viven en tu computador, no en una nube ajena.\nActualizar el programa nunca borra tus ventas.\n🌸\nMi POS — hecho para locales de barrio, restoranes y cafeterías.\nSoftware libre bajo licencia AGPL-3.0 · Código en github.com/Soofiaa/cerveceria_pos\nMi POS · Ayuda\n24\n']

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
    24 páginas WebP y el PDF) porque la vía de subida no acepta binarios.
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
        [aviso, ft.Row([imagen], alignment=ft.MainAxisAlignment.CENTER)],
        scroll=ft.ScrollMode.AUTO, expand=True,
    )
    dlg.title = ft.Text("Manual de Mi POS", color=colors["text"])
    dlg.content = ft.Row(
        [
            ft.Column([buscador, lista], width=250, spacing=8),
            ft.Column([barra, visor], expand=True, spacing=6),
        ],
        width=1040, height=600, spacing=16,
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
