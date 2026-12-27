# Tests de Mi POS

> Archivo generado: no lo edites a mano. Para regenerarlo: `python scripts/gen_tests_doc.py`

Generado el 27-12-2026.

**2852 pruebas** en 137 archivos. Son las que corren en Linux y en Windows en cada pull request y en `main`.

```bash
python -m pytest -q "@tests/excluidas_qt.txt"
```

Fuera de esa cuenta, y declaradas en `tests/excluidas_qt.txt`, quedan 3 archivos completos y 7 pruebas sueltas de la interfaz antigua, que ya no se usa.

| Archivo | Pruebas | Qué revisa |
|---|---:|---|
| `tests/test_0221_comun_y_etiquetas.py` | 4 | 0.2.21: hallazgo Codex PR #89 y etiquetas de hoja más chicas. |
| `tests/test_0222_alto_libre.py` | 18 | 0.2.22: el alto de la etiqueta de hoja lo escribe la usuaria en cm. |
| `tests/test_0223_experiencia_caja.py` | 13 | 0.2.23: experiencia de caja (Sofia, 2026-12-25). |
| `tests/test_actualizacion_0225.py` | 35 | 0.2.25: actualizacion de un clic desde el aviso de version nueva. |
| `tests/test_anulacion_o.py` | 4 | Tests de la Fase O: anulación de venta (core, reportes, API y paridad). |
| `tests/test_api_client.py` | 31 | Tests del cliente de la API (flet_app/api_client.py) y de multicaja.py. |
| `tests/test_api_server.py` | 42 | Tests de la API de la Caja 1 (flet_app/api_server.py). |
| `tests/test_api_server_run.py` | 2 | Tests para comprobar que run() de api_server usa run_simple y arranca correctamente. |
| `tests/test_arranque_0210.py` | 15 | 0.2.10: la ventana nunca parte en blanco. Primero se pinta «Abriendo Mi POS…» y despues se carga. |
| `tests/test_atajos_0210.py` | 12 | 0.2.10: atajos de teclado (F12, F3, Suprimir; en Cobrar F1, F2 y Esc) y columna derecha compacta. |
| `tests/test_auditoria_v.py` | 7 | Fase V: Tests de auditoría (respaldo al cobrar, CSV sin pérdida con categoría/activo, reloj contra ventas, load_config seguro, ruta de inventario única, add_item repetido con mismo ID). |
| `tests/test_ayuda.py` | 6 | Ayuda dentro de la app: visor del manual visual, índice, buscador y acceso cajero. |
| `tests/test_barras_ab.py` | 14 | Fase AB: código de barras (único entre activos, escaneo en el POS, CSV, multi-caja, solo lectura). |
| `tests/test_boleta_openfactura_aa.py` | 24 | Fase AA: boleta electronica con OpenFactura. Sin red: un doble de requests devuelve respuestas con la forma real del sandbox (FOLIO/TOKEN, OF-06...). |
| `tests/test_borrados_0217.py` | 34 | 0.2.17: todo lo que se borra de un ticket queda anotado, sin frenar a quien borra. |
| `tests/test_cajas_aq.py` | 35 | Fase AQ: cupos de cajas cliente segun la licencia (Caja 1). |
| `tests/test_cajero_sin_pin.py` | 12 | Cajero sin PIN, admin con PIN (decisión de Sofia, 2026-12-23, v0.2.3). |
| `tests/test_cajon_0219.py` | 23 | 0.2.19: abrir el cajon de dinero al cobrar en efectivo. Apagado por defecto y nunca frena la venta. |
| `tests/test_categorias_f.py` | 9 |  |
| `tests/test_cero_producto_comun_0212.py` | 4 | 0.2.12: escribir 0 y Enter en el buscador del POS abre «Producto común». |
| `tests/test_chips_reconectar.py` | 2 | POS sin categorías ni frecuentes (0.2.12) y caja adicional: «Reintentar» no necesita re-entrar. |
| `tests/test_cierre_sin_conteo_0215.py` | 12 | 0.2.15: cerrar turno sin contar efectivo (interruptor en Configuracion). |
| `tests/test_clientes_apartado.py` | 9 | Apartado Clientes (reemplaza Fiados) y selector compacto en la venta. |
| `tests/test_clientes_notas.py` | 11 | Cliente de la venta y apartado Clientes: ticket, cobro, API y privacidad. |
| `tests/test_cobro_concurrente.py` | 25 | Cobros simultaneos del mismo ticket (multi-caja): solo debe quedar UNA venta. |
| `tests/test_cola_ventas_0212.py` | 38 | 0.2.12 fase 1: cola de ventas hechas sin conexion. Aqui vive plata ya cobrada: nada se pierde ni se repite. |
| `tests/test_compras_ad.py` | 25 | Fase AD: compras a proveedores, costo promedio ponderado y kardex. |
| `tests/test_comprobante_0210.py` | 22 | 0.2.10: comprobante compacto elegido por Sofia (58 y 80 mm). Sin numero de venta en ninguna parte. |
| `tests/test_comprobante_0220.py` | 8 | 0.2.20: continuacion del nombre alineada bajo el nombre y logo un poco mas grande. |
| `tests/test_concurrencia_5_1c.py` | 14 | Concurrencia multi-caja: Fase 5.1c. |
| `tests/test_config_respaldo_m.py` | 7 | Tests para la configuración atómica y el respaldo automático de la base de datos. |
| `tests/test_config_sin_guardar.py` | 9 | Pantalla completa al partir y aviso de cambios sin guardar en Configuración. |
| `tests/test_consultar_precio_0220.py` | 8 | 0.2.20: «Consultar precio» — ver cuánto cuesta sin agregar al ticket ni modificar nada. |
| `tests/test_copia_caja1_0212.py` | 25 | 0.2.12 fase 1: copia local de productos y configuracion en la caja adicional. |
| `tests/test_corte_luz_0216.py` | 2 | 0.2.16: lo cobrado en la Caja 1 queda escrito en el disco antes de darse por cobrado. |
| `tests/test_descuento_visible.py` | 11 | Tarjeta Descuento bajo el total: visible antes de cobrar, estado por ticket. |
| `tests/test_descuentos_ah.py` | 41 | Fase AH: descuento al total de la venta, al cobrar. |
| `tests/test_developer_boleta.py` | 14 | Usuario Developer oculto: solo Boleta electrónica, sin permiso a nada más. |
| `tests/test_devoluciones_af.py` | 33 | Fase AF: devoluciones parciales de una venta. |
| `tests/test_dividir_am.py` | 36 | Fase AM: dividir la cuenta (por consumo y por monto). |
| `tests/test_dividir_granel_fijo.py` | 72 | QA 0.2.8 fase 1: dividir por consumo una línea de granel vendida «por monto». |
| `tests/test_dividir_solo_restoran_0211.py` | 4 | 0.2.11: «Dividir cuenta» solo aparece en Modo restorán. |
| `tests/test_dte_preparacion_s.py` | 21 | Fase S: preparacion interna para boleta electronica (sin proveedor). |
| `tests/test_envases_as.py` | 29 | Fase AS: envases retornables (tipos, deposito en producto/ticket, devoluciones). |
| `tests/test_envases_as_ui.py` | 25 | Fase AS: tests de interfaz (pagina falsa). Abren controles y simulan toques. |
| `tests/test_envases_montos_as.py` | 7 | Fase AS: montos de punta a punta. Lo que muestra la pantalla (cobro y dividir) contra lo que queda guardado en la venta. Una sola fuente: productos - descuento + depositos - devoluciones. |
| `tests/test_etiqueta_manual_0220.py` | 5 | 0.2.20: etiqueta manual en Etiquetas de precio. |
| `tests/test_etiquetas_au.py` | 19 | Fase AU: etiquetas de precio. |
| `tests/test_etiquetas_hoja.py` | 333 | Etiquetas grandes sin código, en carta, oficio o A4, con vista previa. Nunca imprime de verdad. |
| `tests/test_fase3_servicios.py` | 34 | QA 0.2.8 fase 3, servicios y API: subcuenta con identificador, reloj, PIN del descuento, packs, Developer abierto en la Caja 1, busqueda sin tildes y licencia vencida. |
| `tests/test_fase3_ui.py` | 19 | QA 0.2.8 fase 3, pantallas: subcuenta con respuesta perdida, confirmar la fecha, buscador de packs, busqueda sin tildes en Etiquetas, licencia vencida y manual. |
| `tests/test_fase_y_nuevos.py` | 4 |  |
| `tests/test_fiado_visible_0210.py` | 17 | 0.2.10: fiar no es cobrar. Boton «Dejar fiado» bajo Cobrar, Ayuda en la barra y columna fija. |
| `tests/test_fiados_z.py` | 26 | Fase Z: fiados (clientes con deuda, ventas fiadas y abonos). |
| `tests/test_flet_boletas.py` | 29 | Tests del comprobante interno de venta (flet_app/boletas.py). |
| `tests/test_flet_logic.py` | 16 | Pruebas de la logica pura de flet_app/main.py (funciones REALES, no copias). |
| `tests/test_flet_productos.py` | 28 | Tests de la vista Productos (Fase 2). |
| `tests/test_flet_reportes_config.py` | 58 | Tests de Fase 3 de la app Flet: Reportes, Configuracion y temas. |
| `tests/test_fmt_money_g.py` | 2 |  |
| `tests/test_fotos_al.py` | 48 | Fase AL: foto opcional de cada producto (servicio, API, cache de la caja cliente, respaldo, CSV y UI). |
| `tests/test_ganancia_reportes_h.py` | 2 |  |
| `tests/test_historial_turnos_ai.py` | 13 | Fase AI: historial de turnos (solo admin, conteo ciego, lo guardado al cerrar no se recalcula). |
| `tests/test_horas_dias_0219.py` | 24 | 0.2.19: Reportes › Horas y días. Sofia pidio ver de un vistazo las horas punta y los dias fuertes. |
| `tests/test_idempotencia_api.py` | 94 | QA fase 2 (B2): identificador de operacion en la API de la Caja 1. |
| `tests/test_importar_productos.py` | 17 | Importar productos CSV/Excel con vista previa (v0.2.4). |
| `tests/test_impresora_etiquetas_0210.py` | 10 | 0.2.10: etiquetas directo a la impresora de etiquetas (Windows). Nunca imprime de verdad. |
| `tests/test_instalador_ap.py` | 5 | Fase AP: garantias del instalador revisadas sin compilarlo (el build real lo prueba scripts/probar_instalador.ps1). |
| `tests/test_inventario_an.py` | 22 | Fase AN: inventario opcional por local (apagar no borra nada). |
| `tests/test_inventario_e2.py` | 8 |  |
| `tests/test_inventario_i.py` | 3 |  |
| `tests/test_inventario_producto.py` | 12 | Inventario por producto (v0.2.5) y listados acotados con catálogo grande. |
| `tests/test_licencia_t.py` | 55 | Fase T: verificacion y estado de la licencia. |
| `tests/test_licencia_u.py` | 10 | Fase U: tests específicos de la escalera de licencia (aviso, gracia, solo lectura), reloj atrasado, rechazo de servicios y API, y desbloqueo. |
| `tests/test_lista_compras_e1.py` | 6 |  |
| `tests/test_llave_soporte_0210.py` | 13 | 0.2.10: el candado de Boleta electronica se abre con el archivo llave firmado por soporte. |
| `tests/test_logo_0213.py` | 5 | 0.2.13: logo del negocio dentro de MiPOS, en comprobante y cabecera. |
| `tests/test_medios_029_servicios.py` | 34 | 0.2.9, plata: propina (dividir, devolver, modo local), comprobante, cierre y reportes que cuadran. |
| `tests/test_medios_029_ui.py` | 16 | 0.2.9, pantallas: propina al dividir y con descuento, devolucion, modo local, cierre, reportes, «Hoy» tras reconectar y resultado del ajuste de stock. |
| `tests/test_mesas_ak.py` | 36 | Fase AK: pagina Mesas (listado + diagrama), editor del diagrama y pagina inicial. |
| `tests/test_mesas_r.py` | 29 | Tests de la Fase R: modo mesas (core, configuracion, API, paridad y vista de venta). |
| `tests/test_mesas_vacias_0211.py` | 8 | 0.2.11: tocar una mesa no la ocupa: sin productos sigue «Libre» y solo la que se mira va rellena. |
| `tests/test_migration.py` | 1 |  |
| `tests/test_mixto_ac.py` | 15 | Fase AC: pago mixto (efectivo + tarjeta). |
| `tests/test_modo_cliente.py` | 35 | Tests del modo cliente en la app Flet (Fase 5.1, multi-caja). |
| `tests/test_movimientos_caja_ag.py` | 28 | Fase AG: movimientos de caja (entradas y salidas de efectivo del turno). |
| `tests/test_nombre_negocio_0211.py` | 3 | 0.2.11: el nombre del negocio se ve completo en la barra, en dos líneas si es largo. |
| `tests/test_nombre_ticket_0218.py` | 11 | 0.2.18: doble clic en un ticket para ponerle nombre (opcional). |
| `tests/test_ojo_costo_0210.py` | 6 | 0.2.10: el ojo de Productos esconde el precio de compra de quien mira la pantalla. |
| `tests/test_packs_at.py` | 38 | Fase AT: tests de packs y productos compuestos. |
| `tests/test_pagos_ilustrados.py` | 8 | Metodos de pago ilustrados: tarjetas grandes en el dialogo Cobrar. |
| `tests/test_pesables_por_precio_0212.py` | 10 | 0.2.12: un producto que se pesa parte en «Por monto» (cuanto quiere gastar el cliente) y Esc cancela. |
| `tests/test_pin_cajero_0217.py` | 42 | 0.2.17: PIN opcional para cajeros. Apagado (por defecto) todo sigue como lo decidio Sofia. |
| `tests/test_pin_soporte_0210.py` | 3 | 0.2.10: Mi POS ya no pide ni muestra el PIN de Developer. El candado de Boleta electronica sigue. |
| `tests/test_precios_clp.py` | 17 | Formato de precios CLP: una sola función para mostrar y una para leer montos. |
| `tests/test_primer_inicio.py` | 16 |  |
| `tests/test_product_service.py` | 8 |  |
| `tests/test_producto_comun_q.py` | 22 | Tests de la Fase Q: producto comun en Flet (core, API, paridad y dialogo). |
| `tests/test_productos_paginacion_0211.py` | 26 | 0.2.11: Productos de a 50 por página; pasar de página reemplaza las filas, nunca las acumula. |
| `tests/test_proveedores_ficha.py` | 6 | Ficha de proveedores: datos de contacto y precios desde compras vigentes. |
| `tests/test_pruebas_en_github_0218.py` | 2 | 0.2.18: las pruebas corren solas en GitHub y lo que no corre esta declarado. |
| `tests/test_qa_fase_b.py` | 15 | QA 0.2.2 Fase B (plata): puntos 3, 4, 5, 8, 9 y anti-doble-clic. |
| `tests/test_qa_fase_c.py` | 10 | QA 0.2.2 Fase C: sesion API real (punto 6), CSV de caja adicional (10) y QR de inventario solo admin en la Caja 1 (11). |
| `tests/test_qa_fixes.py` | 7 |  |
| `tests/test_redondeo_aj.py` | 33 | Fase AJ: redondeo legal del efectivo (a la decena, solo efectivo puro, despues del descuento). |
| `tests/test_registro_errores_0216.py` | 15 | 0.2.16: registro de errores de uso, acotado y sin datos sensibles. |
| `tests/test_registro_sin_caja1_0212.py` | 34 | 0.2.12 fase 2: la Caja 1 registra las ventas que una caja adicional hizo sin conexion. Una sola vez cada una. |
| `tests/test_rendimiento.py` | 13 | Rendimiento: lo que se midió y no debe volver (repintados de más, N+1, imágenes repetidas). |
| `tests/test_report_service.py` | 4 |  |
| `tests/test_reportes_cliente_5_2.py` | 46 | Tests de Fase 5.2: Reportes y Configuración en modo cliente. |
| `tests/test_reportes_detalle_0213.py` | 12 | 0.2.13 punto 3: Reportes con subsecciones y detalle de cada venta. |
| `tests/test_reportes_muchos_bajos.py` | 10 | Reportes con más de 100 productos con stock bajo: el aviso usaba un color inexistente y fallaba. |
| `tests/test_reportes_n.py` | 7 | Fase N: carrera del ticket cobrado, ganancia historica estable y Top productos por nombre. |
| `tests/test_respaldo_externo_0216.py` | 19 | 0.2.16: respaldo externo automatico (todo en carpetas temporales). |
| `tests/test_respuesta_perdida_ui.py` | 37 | QA fase 2 (B2): la Caja 1 procesa, la respuesta se pierde y la persona reintenta en pantalla. |
| `tests/test_restaurar_ao.py` | 19 | Fase AO: restaurar un respaldo desde la app (Caja 1, solo admin). |
| `tests/test_rut_config_0210.py` | 13 | 0.2.10: el RUT del negocio se ve siempre con puntos y guion. |
| `tests/test_rut_opcional_0210.py` | 5 | 0.2.10: el RUT en el comprobante es opcional: se puede guardar sin mostrarlo. |
| `tests/test_sales_service.py` | 5 |  |
| `tests/test_seguridad_5_1b.py` | 5 | Tests de seguridad Fase 5.1b: registro de intentos fallidos y clave enmascarada. |
| `tests/test_shouldfix_auditoria.py` | 10 | Tests de la Fase D: los 4 should-fix de la auditoria. |
| `tests/test_stock_bajo_insignia.py` | 6 | Stock bajo sin popup: insignia en Productos, aviso suave y filtro. |
| `tests/test_tanda_chica.py` | 5 | Tanda chica: logo con selector, atajos, aviso de stock bajo y propina. |
| `tests/test_tanda_y_vacio_027.py` | 3 | 0.2.7: aviso de la grilla del POS solo cuando corresponde. (Productos: test_productos_paginacion_0211.) |
| `tests/test_textos_de_ayuda_completos.py` | 1 | Los textos de ayuda bajo un campo se leen completos: Flutter los corta con «…» si no se les dan líneas. |
| `tests/test_ticket_service.py` | 7 |  |
| `tests/test_ticket_sin_conexion_0224.py` | 8 | 0.2.24: el ticket a medio armar sin conexion se guarda en disco y se retoma al reabrir. |
| `tests/test_turno_sin_caja1_0212.py` | 60 | 0.2.12 fase 3: turno, sesion y reapertura de la caja adicional sin la Caja 1. |
| `tests/test_turno_ui.py` | 4 |  |
| `tests/test_turnos_ar.py` | 12 | Fase AR: turnos remotos con su caja correcta (identidad = caja_id admitido por la Fase AQ). |
| `tests/test_usuarios_w.py` | 33 | Fase W: usuarios con rol y PIN (servicio, sesion y API). |
| `tests/test_vender_sin_caja1_0212.py` | 49 | 0.2.12 fase 2: la caja adicional vende sin la Caja 1 y sincroniza al volver. |
| `tests/test_venta_peso_ae.py` | 65 | Fase AE: venta por peso. |
| `tests/test_venta_rapida.py` | 6 | Venta rápida 0.2.6: lector sin pintar código, frecuentes, categorías, quitar de un toque (lógica) y stock cero que avisa suave. |
| `tests/test_venta_rapida_0213.py` | 11 | 0.2.13: venta mas rapida en caja, a pedido del local. |
| `tests/test_ventas_dia_p.py` | 15 | Tests de la Fase P: fechas en formato chileno, rangos rapidos e indicador de ventas del dia. |
| `tests/test_ventas_hoy_y_reportes_0214.py` | 9 | Reportes > Ventas siempre muestra el listado, POS abre las ventas de hoy y cobrar no deja avisos. |
| `tests/test_version_diagnostico_0218.py` | 28 | 0.2.18: version a la vista, aviso de version nueva y archivo de diagnostico. |
