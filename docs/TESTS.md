# Tests de Mi POS

> Archivo generado automaticamente. No lo edites a mano.
> Para regenerarlo tras cambiar la suite, corre: `python scripts/gen_tests_doc.py`

Generado el 2026-12-17.

**Total de tests: 1273** en 65 archivos.

## tests/test_anulacion_o.py (4)

- test_anular_devuelve_stock_y_salta_producto_comun
- test_anular_dos_veces_o_id_inexistente_lanza_value_error
- test_reportes_excluyen_ventas_anuladas_y_list_sales_la_mantiene
- test_api_ruta_y_paridad_backend

## tests/test_api_client.py (30)

- test_flujo_de_venta_completo_desde_el_cliente
- test_los_ids_de_venta_son_los_del_servidor_aunque_haya_dos_cajas
- test_dos_cajas_ven_los_mismos_tickets_y_productos
- test_objetos_inexistentes_devuelven_none_o_vacio
- test_rechazo_del_servidor_es_apierror_con_mensaje
- test_cobrar_dos_veces_la_segunda_es_rechazada
- test_sin_conexion_lanza_sinconexion_en_cada_operacion[exc0]
- test_sin_conexion_lanza_sinconexion_en_cada_operacion[exc1]
- test_sin_conexion_lanza_sinconexion_en_cada_operacion[exc2]
- test_is_alive_es_falso_sin_conexion_y_no_lanza
- test_respuesta_que_no_es_json_o_error_500_cuenta_como_sin_conexion
- test_timeouts_cortos_para_no_colgar_la_caja
- test_modo_por_defecto_es_server_y_el_numero_de_caja_1
- test_los_tres_modos_se_guardan_y_se_leen[standalone]
- test_los_tres_modos_se_guardan_y_se_leen[server]
- test_los_tres_modos_se_guardan_y_se_leen[client]
- test_guardar_modo_no_pisa_el_resto_de_la_config
- test_normalizar_direccion_del_servidor[192.168.1.10-http://192.168.1.10:8780]
- test_normalizar_direccion_del_servidor[http://10.0.0.2:9000-http://10.0.0.2:9000]
- test_normalizar_direccion_del_servidor[caja1.local-http://caja1.local:8780]
- test_normalizar_direccion_del_servidor[http://192.168.1.10:8780/-http://192.168.1.10:8780]
- test_normalizar_direccion_del_servidor[-]
- test_normalizar_direccion_del_servidor[   -]
- test_normalizar_direccion_del_servidor[None-]
- test_normalizar_direccion_del_servidor[ftp://x-]
- test_normalizar_direccion_del_servidor[not a url-]
- test_normalizar_direccion_del_servidor[10.0.0.1:99999-]
- test_valores_raros_en_config_caen_a_los_defaults
- test_modo_invalido_al_guardar_se_rechaza
- test_standalone_no_necesita_servidor_ni_url

## tests/test_api_server.py (42)

- test_health
- test_config_devuelve_datos_del_negocio_para_el_comprobante
- test_ruta_inexistente_y_metodo_no_permitido_son_json
- test_listar_y_buscar_productos
- test_producto_exacto_y_get
- test_crear_listar_y_borrar_ticket
- test_agregar_linea_usa_el_precio_del_servidor
- test_agregar_el_mismo_producto_acumula_cantidad
- test_agregar_linea_con_datos_invalidos_da_400[body0]
- test_agregar_linea_con_datos_invalidos_da_400[body1]
- test_agregar_linea_con_datos_invalidos_da_400[body2]
- test_agregar_linea_con_datos_invalidos_da_400[body3]
- test_agregar_linea_con_datos_invalidos_da_400[body4]
- test_agregar_linea_con_datos_invalidos_da_400[body5]
- test_agregar_linea_con_datos_invalidos_da_400[body6]
- test_agregar_linea_producto_o_ticket_inexistente_o_inactivo
- test_cambiar_cantidad_y_quitar_linea
- test_cantidad_cero_elimina_la_linea
- test_cobrar_descuenta_stock_y_devuelve_id_de_venta
- test_los_ids_de_venta_los_asigna_el_servidor_en_secuencia
- test_cobrar_con_stock_negativo_avisa_pero_vende
- test_cobrar_ticket_vacio_da_409
- test_cobrar_con_medio_de_pago_invalido_da_400[body0]
- test_cobrar_con_medio_de_pago_invalido_da_400[body1]
- test_cobrar_con_medio_de_pago_invalido_da_400[body2]
- test_cobrar_dos_veces_el_mismo_ticket_solo_vende_una_vez
- test_medio_de_pago_del_ticket
- test_comprobante_trae_ids_items_y_datos_del_negocio
- test_cuerpo_que_no_es_json_no_rompe_el_servidor
- test_error_inesperado_no_filtra_el_traceback
- test_con_token_configurado_las_rutas_exigen_la_clave
- test_health_no_pide_clave_para_poder_diagnosticar_la_conexion
- test_sin_token_configurado_la_api_responde_401_no_queda_abierta
- test_token_vacio_o_solo_espacios_cuenta_como_sin_token[]
- test_token_vacio_o_solo_espacios_cuenta_como_sin_token[   ]
- test_token_vacio_o_solo_espacios_cuenta_como_sin_token[None]
- test_el_arranque_del_servidor_genera_y_guarda_una_clave_si_falta
- test_el_arranque_no_cambia_una_clave_que_ya_existe
- test_dos_arranques_sin_clave_dejan_una_sola_y_estable
- test_las_claves_generadas_son_distintas_entre_instalaciones
- test_el_cliente_manda_la_clave_y_el_rechazo_es_un_error_claro
- test_dos_cajas_cobran_el_mismo_ticket_a_la_vez_solo_una_vende

## tests/test_api_server_run.py (2)

- test_api_server_run_uses_run_simple
- test_api_server_run_smoke_real

## tests/test_apply_theme.py (7)

- test_apply_theme_does_not_raise[neutro]
- test_apply_theme_does_not_raise[cerveceria]
- test_apply_theme_does_not_raise[oscuro]
- test_apply_theme_does_not_raise[menta]
- test_apply_theme_does_not_raise[lila]
- test_apply_theme_does_not_raise[grafito]
- test_apply_theme_reads_business_name_from_config

## tests/test_auditoria_v.py (7)

- test_backup_diario_al_cobrar
- test_csv_productos_categoria_y_activo
- test_csv_productos_compatibilidad_antigua_y_negativos
- test_reloj_atrasado_contra_ventas
- test_load_config_seguro_y_copia
- test_ruta_inventario_protegida
- test_remote_backend_add_item_retorna_id

## tests/test_barras_ab.py (14)

- test_codigo_unico_se_guarda_y_se_normaliza
- test_duplicado_rechazado_al_crear_y_al_editar
- test_codigo_de_un_producto_inactivo_se_puede_reusar
- test_migracion_desde_unique_antiguo_es_idempotente
- test_buscador_de_productos_encuentra_por_codigo
- test_escanear_agrega_y_vuelve_a_escanear_suma_cantidad
- test_enter_con_el_buscador_vacio_no_abre_dialogo
- test_codigo_desconocido_avisa_y_ofrece_crear_con_el_codigo
- test_codigo_desconocido_sin_admin_solo_avisa
- test_caja_cliente_resuelve_el_codigo_por_api
- test_csv_exporta_codigobarras_y_reimporta
- test_csv_sin_columna_de_codigo_importa_y_conserva_codigo
- test_csv_con_cabecera_antigua_codigobarra
- test_solo_lectura_bloquea_editar_el_codigo

## tests/test_boleta_openfactura_aa.py (24)

- test_defaults_sandbox_y_boleta_apagada
- test_la_api_key_no_esta_en_el_repo
- test_boleta_apagada_no_emite
- test_emision_ok_guarda_folio_estado_y_respuesta
- test_error_de_red_deja_pendiente_y_la_venta_cobrada
- test_reintento_no_duplica_folio
- test_cola_recupera_tras_volver_la_red_y_procesa_al_cobrar
- test_sin_red_la_cola_corta_en_el_primero
- test_rechazo_del_proveedor_queda_en_error
- test_faltan_datos_del_negocio_no_llama_al_proveedor
- test_sin_apikey_no_llama_al_proveedor
- test_simulacion_sigue_igual
- test_anular_boleta_emitida_encola_nota_de_credito
- test_anulacion_sin_red_deja_la_nota_en_cola_y_no_duplica
- test_anular_con_boleta_en_cola_emite_y_luego_encola_la_nota
- test_anular_boleta_nunca_enviada_la_descarta
- test_anular_por_api_encola_nota_de_credito
- test_venta_fiada_emite_boleta_al_fiar
- test_venta_fiada_sin_red_queda_en_cola
- test_abonar_no_emite_ningun_documento[1000]
- test_abonar_no_emite_ningun_documento[2380]
- test_solo_lectura_no_emite
- test_migracion_de_fase_s_conserva_datos_y_permite_nota
- test_venta_existente_por_otro_metodo_no_cambia

## tests/test_cajas_aq.py (35)

- test_id_se_genera_una_vez_y_se_guarda
- test_corregir_conexion_conserva_el_id
- test_licencia_de_n_cajas_admite_n_menos_1[1-0]
- test_licencia_de_n_cajas_admite_n_menos_1[2-1]
- test_licencia_de_n_cajas_admite_n_menos_1[3-2]
- test_mensaje_sin_cupo_claro
- test_sin_licencia_es_1_caja
- test_licencia_alterada_es_1_caja
- test_vencida_o_solo_lectura_usa_sus_cajas_y_no_escribe
- test_ultimo_cupo_con_concurrencia
- test_caja_conocida_entra_con_otro_nombre_o_ip
- test_ultima_vez_no_se_escribe_en_cada_llamada
- test_telefono_health_e_inventario_publico_no_usan_cupo
- test_clave_mala_no_registra
- test_id_invalido_se_rechaza_y_no_registra[]
- test_id_invalido_se_rechaza_y_no_registra[corto]
- test_id_invalido_se_rechaza_y_no_registra[AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA]
- test_id_invalido_se_rechaza_y_no_registra[gggggggggggggggggggggggggggggggg]
- test_id_invalido_se_rechaza_y_no_registra[aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa]
- test_id_invalido_en_el_servicio[aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n]
- test_id_invalido_en_el_servicio[None]
- test_id_invalido_en_el_servicio[123]
- test_bajar_licencia_no_borra_y_bloquea_las_ultimas
- test_liberar_cupo_y_registrar_otra
- test_liberar_solo_admin_y_solo_caja1
- test_api_no_permite_liberar
- test_migracion_idempotente_y_version
- test_migracion_desde_base_v1
- test_caja_rechazada_ve_el_motivo_en_el_login_y_no_pierde_config
- test_motivo_login_sin_red_sigue_igual
- test_paridad_local_y_remota
- test_config_caja1_muestra_cupos_y_libera_con_confirmacion
- test_config_cajero_no_libera
- test_config_caja_cliente_no_ve_cupos
- test_config_sin_tabla_no_se_cae

## tests/test_categorias_f.py (9)

- test_category_service_crud_and_validation
- test_migration_and_db_schema
- test_product_service_category_integration
- test_productos_view_filter_and_dropdown
- test_dialogo_nuevo_muestra_selector_con_categorias
- test_guardar_con_categoria_elegida_persiste_category_id
- test_filtro_por_categoria_deja_solo_los_de_esa_categoria
- test_nueva_categoria_desde_formulario_queda_seleccionada
- test_nueva_categoria_duplicada_muestra_error_y_no_cierra

## tests/test_cobro_concurrente.py (25)

- test_dos_cobros_simultaneos_del_mismo_ticket_dejan_una_sola_venta
- test_el_segundo_cobro_falla_limpio_con_ticket_no_existe
- test_muchos_cobros_a_la_vez_del_mismo_ticket_dejan_una_venta
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[0]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[1]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[2]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[3]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[4]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[5]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[6]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[7]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[8]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[9]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[10]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[11]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[12]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[13]
- test_la_carrera_no_aparece_en_ninguna_de_varias_rondas[14]
- test_cobros_simultaneos_de_tickets_distintos_se_hacen_todos
- test_ticket_con_dos_cobros_en_paralelo_y_otro_independiente
- test_cobro_de_un_solo_hilo_sigue_igual
- test_cobrar_un_ticket_que_ya_no_existe_sigue_siendo_valueerror
- test_cobrar_un_ticket_vacio_sigue_siendo_valueerror_y_no_deja_la_base_bloqueada
- test_el_stock_negativo_sigue_avisando_y_vendiendo
- test_si_el_cobro_falla_a_mitad_no_queda_venta_a_medias

## tests/test_compras_ad.py (25)

- test_compra_por_unidad_suma_stock_y_kardex
- test_compra_por_peso_en_gramos_con_costo_por_kilo
- test_promedio_ponderado_con_stock_previo
- test_promedio_ponderado_por_peso_pondera_gramos
- test_promedio_sin_stock_previo_toma_costo_nuevo[0]
- test_promedio_sin_stock_previo_toma_costo_nuevo[-3]
- test_aviso_costo_mayor_o_igual_al_precio
- test_compra_rechaza_lineas_invalidas
- test_cajero_rechazado
- test_solo_lectura_bloquea_todo
- test_kardex_de_venta_anulacion_y_devolucion
- test_ajuste_y_merma_con_motivo
- test_merma_que_dejaria_negativo_se_rechaza
- test_edicion_manual_y_adjust_stock_dejan_ajuste
- test_kardex_de_importacion_csv
- test_anular_compra_con_stock_suficiente
- test_anular_compra_sin_stock_suficiente_pide_ajuste
- test_costo_sin_compra_nunca_negativo
- test_cajero_no_anula
- test_migracion_con_datos_existentes_y_saldo_inicial_idempotente
- test_eliminar_producto_con_compras_se_rechaza
- test_api_paridad_con_local
- test_api_errores_y_permisos
- test_ui_nueva_compra_detalle_y_anular
- test_ui_kardex_muestra_fecha_y_registra_merma

## tests/test_concurrencia_5_1c.py (14)

- test_add_item_concurrente_mismo_ticket_sin_unidades_perdidas
- test_add_item_concurrente_mismo_producto_diferente_precio_crea_lineas
- test_cobrar_con_expected_total_correcto_pasa
- test_cobrar_con_expected_total_distinto_valueerror_y_ticket_intacto
- test_doble_cobro_simultaneo_pay_method_distinto_una_sola_venta
- test_adjust_item_qty_concurrente_suma_todo
- test_adjust_item_qty_a_0_elimina_la_linea
- test_api_charge_expected_total_no_calza_409_y_sin_venta
- test_api_charge_expected_total_correcto_crea_venta
- test_api_adjust_suma_y_resta
- test_api_adjust_delta_invalido_400
- test_api_adjust_item_inexistente_404
- test_modo_cliente_al_arrancar_con_tickets_abiertos_no_adopta_ni_uno
- test_modo_cliente_tras_cobro_ticket_activo_es_nuevo_aunque_haya_vacio

## tests/test_config.py (3)

- test_save_and_load_roundtrip
- test_corrupt_json_returns_defaults
- test_unknown_theme_falls_back_to_neutro

## tests/test_config_respaldo_m.py (7)

- test_save_config_atomic_write_and_load_roundtrip
- test_load_config_corrupt_json_renames_and_returns_defaults
- test_load_config_missing_file_creates_and_returns_defaults
- test_bootstrap_creates_backup_of_existing_db
- test_bootstrap_no_duplicate_backup_same_day
- test_bootstrap_backup_pruning_keeps_14_most_recent
- test_bootstrap_backup_failure_does_not_block_startup

## tests/test_descuentos_ah.py (41)

- test_calcula_porcentaje_y_monto[1000-porcentaje-10-100]
- test_calcula_porcentaje_y_monto[1001-porcentaje-50-501]
- test_calcula_porcentaje_y_monto[1001-porcentaje-15-150]
- test_calcula_porcentaje_y_monto[999-porcentaje-1-10]
- test_calcula_porcentaje_y_monto[5000-monto-4999-4999]
- test_descuento_invalido[1000-porcentaje-0-entre 1 y 99]
- test_descuento_invalido[1000-porcentaje-100-entre 1 y 99]
- test_descuento_invalido[1000-monto-1000-mayor que el subtotal]
- test_descuento_invalido[1000-monto-1500-mayor que el subtotal]
- test_descuento_invalido[1000-monto-0-mayor que \\$0]
- test_descuento_invalido[1000-monto-10-entero]
- test_descuento_invalido[1000-monto-True-entero]
- test_descuento_invalido[1000-otro-10-inv\xe1lido]
- test_descuento_invalido[1-porcentaje-1-mayor que \\$0]
- test_prorrateo_exacto_con_lineas_desiguales_peso_y_comun
- test_prorrateo_mayor_resto
- test_cajero_sin_pin_rechazado_sin_venta
- test_cajero_con_pin_malo_rechazado_sin_venta[0000]
- test_cajero_con_pin_malo_rechazado_sin_venta[1357]
- test_admin_desactivado_no_autoriza
- test_cajero_con_pin_de_admin_guarda_quien_autoriza
- test_admin_directo_sin_pin
- test_descuento_mayor_o_igual_al_subtotal_no_vende
- test_sin_descuento_queda_en_cero
- test_solo_lectura_bloquea
- test_fiado_queda_por_el_neto
- test_mixto_suma_el_neto
- test_cierre_de_turno_cuenta_el_neto
- test_ganancia_reportes_y_top_netos
- test_csv_total_neto_y_descuento_aparte
- test_reporte_muestra_descuentos_del_periodo
- test_devolucion_parcial_neta_y_total_por_partes
- test_devolucion_neta_con_varias_lineas_y_peso
- test_anulacion_revierte_el_neto
- test_comprobante_muestra_subtotal_descuento_total
- test_boleta_y_nota_61_con_montos_netos
- test_api_paridad_con_local
- test_api_cajero_pin_y_errores
- test_migracion_con_ventas_existentes_es_idempotente
- test_vista_previa_del_dialogo
- test_pantalla_cobra_con_descuento_en_caja_cliente

## tests/test_devoluciones_af.py (33)

- test_devolucion_parcial_por_unidad_reparte_monto_y_ganancia
- test_por_peso_la_ultima_devolucion_cierra_exacto
- test_tope_por_peso_se_informa_con_unidad
- test_devolucion_invalida_no_toca_nada[lineas0-efectivo-al menos]
- test_devolucion_invalida_no_toca_nada[lineas1-efectivo-enteros]
- test_devolucion_invalida_no_toca_nada[lineas2-efectivo-mayor que 0]
- test_devolucion_invalida_no_toca_nada[lineas3-fiado-Medio]
- test_devolucion_invalida_no_toca_nada[lineas4-efectivo-no es de esta venta]
- test_devolucion_invalida_no_toca_nada[lineas5-efectivo-quedan 3]
- test_sin_turno_no_se_devuelve
- test_no_vuelve_al_stock_si_se_pide_y_anulada_no_se_devuelve
- test_cajero_no_devuelve
- test_devolucion_de_venta_fiada_rebaja_deuda_y_sale_en_historial
- test_cierre_de_turno_y_resumen_restan_lo_devuelto
- test_csv_lleva_tipo_y_devolucion_negativa
- test_api_paridad_con_local
- test_api_errores
- test_ui_boton_devolver_abre_dialogo_y_registra
- test_ui_historial_visible_aunque_no_quede_nada
- test_devolucion_encola_y_emite_nota_61_parcial
- test_dos_devoluciones_dos_notas_y_la_anulacion_aparte
- test_boleta_pendiente_la_nota_se_encola_al_emitirse
- test_boleta_apagada_o_simulada_no_llama_ni_crea_nota[cfg0]
- test_boleta_apagada_o_simulada_no_llama_ni_crea_nota[cfg1]
- test_devolucion_por_api_emite_la_nota
- test_top_products_resta_devoluciones_en_su_fecha
- test_ticket_promedio_y_margen_despues_de_restar
- test_devolucion_en_fecha_distinta_a_la_venta
- test_csv_con_anulada_no_suma_al_neto
- test_producto_comun_no_vuelve_al_stock
- test_venta_mixta_reembolso_sale_del_medio_elegido
- test_turno_cerrado_la_devolucion_va_al_turno_nuevo
- test_el_turno_se_lee_dentro_de_la_transaccion

## tests/test_dividir_am.py (36)

- test_consumo_con_resto_deja_la_mesa_con_su_total_nuevo
- test_consumo_sin_resto_cierra_el_ticket_y_libera_la_mesa
- test_consumo_gramos_parciales
- test_consumo_nunca_divide_mas_de_lo_que_hay[sel0-quedan]
- test_consumo_nunca_divide_mas_de_lo_que_hay[sel1-ya no est\xe1]
- test_consumo_nunca_divide_mas_de_lo_que_hay[sel2-al menos]
- test_consumo_nunca_divide_mas_de_lo_que_hay[sel3-mayor que 0]
- test_consumo_nunca_divide_mas_de_lo_que_hay[sel4-dos veces]
- test_consumo_nunca_divide_mas_de_lo_que_hay[sel5-enteros]
- test_dos_cajas_no_cobran_lo_mismo
- test_subcuenta_fiada_mixta_con_descuento_y_redondeo
- test_cajero_subcuenta_con_descuento_pide_pin
- test_expected_total_de_la_subcuenta
- test_partes_iguales_reparte_el_resto_en_las_primeras
- test_por_monto_bloqueado_si_no_cuadra[pagos0-Faltan \\$500]
- test_por_monto_bloqueado_si_no_cuadra[pagos1-Sobran \\$500]
- test_por_monto_bloqueado_si_no_cuadra[pagos2-al menos 2]
- test_por_monto_bloqueado_si_no_cuadra[pagos3-efectivo, cr\xe9dito]
- test_por_monto_bloqueado_si_no_cuadra[pagos4-efectivo, cr\xe9dito]
- test_por_monto_bloqueado_si_no_cuadra[pagos5-mayor que]
- test_por_monto_bloqueado_si_no_cuadra[pagos6-mayor que]
- test_por_monto_suma_exacta_una_venta_con_sus_pagos
- test_por_monto_con_descuento_suma_al_neto
- test_redondeo_solo_si_todos_pagan_en_efectivo
- test_por_monto_ticket_cambiado_o_solo_lectura
- test_por_monto_sin_turno_no_cobra
- test_cierre_e_historial_sin_doble_conteo
- test_anular_venta_dividida_revierte_todos_los_pagos
- test_devolucion_de_venta_dividida_como_hoy
- test_migracion_idempotente
- test_api_paridad_con_local
- test_api_valida_igual_que_el_servidor
- test_consumo_preview_y_monto_preview
- test_ui_por_monto_bloquea_hasta_cuadrar_y_cobra_en_caja_cliente
- test_ui_cancelar_no_cambia_nada
- test_ui_por_consumo_abre_el_cobro_de_la_subcuenta

## tests/test_dte_preparacion_s.py (21)

- test_migracion_crea_la_tabla_y_es_idempotente
- test_defaults_de_config
- test_calcular_desglose[1190-1000-190]
- test_calcular_desglose[100-84-16]
- test_calcular_desglose[0-0-0]
- test_registrar_documento_es_idempotente
- test_emisor_simulado_deja_simulada_sin_folio
- test_emisor_que_falla_deja_error_y_la_cola_lo_recupera
- test_documento_de_venta_none_si_no_hay
- test_cobro_local_con_dte_apagado_no_crea_documento
- test_cobro_local_con_dte_encendido_queda_simulada
- test_cobro_por_api_crea_un_solo_documento
- test_si_el_emisor_falla_el_cobro_se_completa
- test_si_el_dte_revienta_el_cobro_se_completa
- test_anular_venta_deja_el_documento_anulado
- test_anular_por_api_deja_el_documento_anulado
- test_comprobante_lleva_linea_solo_si_simulada
- test_list_sales_incluye_dte_estado
- test_etiqueta_de_boleta_en_reportes
- test_bloque_dte_en_modo_servidor
- test_bloque_dte_en_modo_cliente_solo_informa

## tests/test_envases_as.py (29)

- test_admin_crea_tipos_y_activa_desactiva
- test_solo_admin_configura_tipos
- test_producto_por_unidad_lleva_envase_y_por_peso_no
- test_sin_tipos_la_funcion_no_estorba
- test_deposito_se_cobra_por_defecto_en_ticket
- test_trajo_los_envases_limpia_el_deposito
- test_envase_parcial
- test_devolucion_en_ticket_descuenta_el_total
- test_devolucion_sola_en_efectivo_exige_turno
- test_devolucion_sola_sin_turno_se_rechaza
- test_envases_antiguos_permiten_saldo_negativo
- test_neto_negativo_solo_efectivo
- test_cambiar_cantidad_no_deja_envases_traidos_imposibles
- test_descuento_ajusta_solo_productos_envases_aparte
- test_redondeo_efectivo_incluye_depositos
- test_mixto_usa_total_neto
- test_fiado_usa_total_neto
- test_neto_negativo_no_permite_fiado
- test_dividido_por_consumo_deposito_sigue_su_linea
- test_dividido_por_monto_deposito_sigue_su_linea
- test_anular_venta_revierte_movimientos_envase
- test_devolver_producto_no_devuelve_deposito_solo
- test_cierre_cuadra_con_depositos_y_devoluciones_solas
- test_reporte_ventas_no_infla_con_depositos
- test_resumen_por_tipo_envases
- test_envases_funcionan_con_inventario_apagado
- test_multi_caja_turno_correcto
- test_csv_import_sin_columnas_envase_conserva_asignacion
- test_export_csv_no_inventa_columnas_envase

## tests/test_envases_as_ui.py (25)

- test_ui_config_crear_editar_y_desactivar_tipo
- test_ui_config_deposito_invalido_no_guarda
- test_ui_config_cajero_no_configura
- test_ui_config_caja_remota_no_configura
- test_ui_config_solo_lectura_se_ve_y_no_cambia
- test_ui_reportes_sin_tipos_no_hay_seccion
- test_ui_reportes_saldo_negativo_se_ve_negativo
- test_ui_ticket_deposito_separado_y_trajo_todos
- test_ui_ticket_envase_parcial
- test_ui_ticket_parcial_fuera_de_rango_no_se_guarda
- test_ui_bajar_cantidad_tras_marcar_traidos_no_deja_imposibles
- test_ui_devolver_envases_a_ticket
- test_ui_devolver_envases_sola_en_efectivo
- test_ui_devolver_sola_sin_turno_avisa_y_no_registra
- test_ui_devolver_envase_inactivo_se_ofrece_marcado
- test_ui_sin_tipos_no_hay_boton_devolver
- test_ui_neto_negativo_bloquea_fiado_tarjeta_y_dividir
- test_ui_comprobante_tiene_lineas_separadas_de_envase
- test_ui_campo_envase_visible_solo_por_unidad_y_con_tipos
- test_ui_campo_envase_no_aparece_sin_tipos
- test_ui_campo_envase_no_aparece_en_producto_comun
- test_ui_guardar_producto_asigna_tipo_y_cantidad
- test_ui_producto_por_peso_guarda_sin_envase
- test_ui_producto_remote_asigna_envase_por_api
- test_ui_cajero_ve_el_envase_pero_no_lo_cambia

## tests/test_envases_montos_as.py (7)

- test_cobro_con_deposito_2000_mas_300_es_2300_en_pantalla_y_venta
- test_descuento_10_por_ciento_solo_productos_200_total_2100
- test_devolucion_en_ticket_y_mixto_las_partes_suman_el_neto
- test_dividir_por_monto_reparte_el_total_con_envases
- test_dividir_por_monto_sin_envases_no_suma_2000_bloquea
- test_dividir_por_consumo_subcuenta_lleva_su_deposito_y_el_resto_el_suyo
- test_neto_negativo_solo_efectivo_y_venta_guarda_el_negativo

## tests/test_fase_y_nuevos.py (4)

- test_cierre_conteo_ciego_y_diferencia
- test_esperado_tarjeta_fuera_del_conteo
- test_admin_cierra_turno_ajeno
- test_caja_cliente_nombre_distinto

## tests/test_fiados_z.py (25)

- test_fiar_sin_cliente_se_rechaza_y_no_toca_nada
- test_fiar_a_cliente_inexistente_o_inactivo_se_rechaza
- test_venta_fiada_descuenta_stock_y_suma_deuda
- test_otro_medio_no_guarda_cliente
- test_fiado_no_entra_al_efectivo_esperado_del_turno
- test_cliente_nombre_obligatorio_y_unico
- test_abono_parcial_y_total
- test_abono_invalido_se_rechaza[0-efectivo]
- test_abono_invalido_se_rechaza[-5-efectivo]
- test_abono_invalido_se_rechaza[True-efectivo]
- test_abono_invalido_se_rechaza[100-efectivo]
- test_abono_invalido_se_rechaza[100-transferencia]
- test_abono_invalido_se_rechaza[100-fiado]
- test_abono_en_efectivo_suma_al_turno_de_quien_lo_recibe
- test_sin_turno_abierto_no_se_recibe_abono_en_efectivo
- test_anular_venta_fiada_rebaja_la_deuda
- test_deudores_ordenados_por_saldo_y_buscador
- test_historial_compras_y_abonos
- test_solo_lectura_no_fia_ni_abona
- test_fiar_y_abonar_por_api
- test_api_fiados_valida_entrada_y_usuario
- test_api_solo_lectura_bloquea_fiar_y_abonar
- test_ui_cobro_fiado_crea_cliente_ahi_mismo
- test_ui_pestana_fiados_lista_detalle_y_abono
- test_fiados_desactivados_bloquean_fiar_pero_no_abonar

## tests/test_flet_boletas.py (29)

- test_build_receipt_con_vuelto
- test_build_receipt_tarjeta_sin_vuelto
- test_build_receipt_venta_inexistente
- test_receipt_text_contenido_y_ancho[32]
- test_receipt_text_contenido_y_ancho[42]
- test_escpos_bytes
- test_build_pdf
- test_mailto_url
- test_is_valid_email
- test_send_email_smtp_adjunta_pdf
- test_send_email_smtp_errores
- test_send_escpos_network_a_socket_local
- test_send_escpos_network_sin_ip
- test_settings_guardar_y_cargar
- test_password_dpapi_ida_y_vuelta
- test_correo_viene_apagado_por_defecto
- test_modo_recomendado_es_impresora_de_windows
- test_pdf_incluye_rut_direccion_y_telefono_de_la_config
- test_pdf_mantiene_titulo_aviso_numero_fecha_y_gracias
- test_pdf_con_campos_vacios_no_imprime_lineas_en_blanco
- test_pdf_no_se_rompe_con_valores_raros_en_config[cfg0]
- test_pdf_no_se_rompe_con_valores_raros_en_config[cfg1]
- test_pdf_no_se_rompe_con_valores_raros_en_config[cfg2]
- test_pdf_no_se_rompe_con_valores_raros_en_config[cfg3]
- test_pdf_separadores_entre_encabezado_items_y_totales
- test_pdf_es_blanco_y_negro_ancho_ticket_sin_imagenes
- test_pdf_nombre_largo_cabe_en_el_ancho_del_ticket
- test_pdf_cambios_no_tocan_el_contenido_de_la_venta
- test_pdf_de_ejemplo_para_revisar

## tests/test_flet_logic.py (16)

- test_get_next_ticket_number
- test_get_next_ticket_number_ignora_nombres_libres
- test_parse_price_como_qt
- test_fmt_money
- test_cash_status
- test_charge_summary_incluye_vuelto_y_stock
- test_medios_de_pago_iguales_a_qt
- test_find_product_casos
- test_find_product_excluye_producto_comun
- test_items_total_y_find_empty_ticket
- test_low_stock_remaining
- test_search_grid_products_vacio_no_muestra_nada
- test_search_grid_products_filtra_y_excluye_comun
- test_search_grid_products_limita_resultados
- test_low_stock_messages_se_recalcula_al_bajar_cantidad
- test_hoy_label_pluraliza_ventas

## tests/test_flet_productos.py (28)

- test_parse_money
- test_reactivar_producto
- test_create_duplicate_barcode
- test_view_lists_products_and_marks_low_stock
- test_view_toggle_inactivos
- test_view_search_filters
- test_view_common_product_has_no_quitar
- test_dialog_create_product_saves
- test_dialog_duplicate_barcode_keeps_dialog_open
- test_nav_switches_views
- test_view_does_not_add_picker_at_startup
- test_boton_agregar_producto_abre_dialogo
- test_boton_editar_abre_dialogo_con_datos
- test_boton_quitar_sin_ventas_pide_confirmacion_y_borra
- test_boton_quitar_con_ventas_ofrece_desactivar
- test_boton_reactivar_vuelve_a_activar
- test_boton_guardar_lista_es_async
- test_export_saves_to_chosen_path
- test_pos_grilla_solo_aparece_al_buscar
- test_cobro_ofrece_imprimir_comprobante_sin_correo_por_defecto
- test_cobro_ofrece_correo_si_esta_activado
- test_venta_cobrada_no_tiene_boton_unico_imprimir_comprobante
- test_guardar_comprobante_en_ruta_elegida
- test_guardar_comprobante_cancelado_no_genera_pdf
- test_imprimir_con_exito_avisa_enviado
- test_imprimir_con_error_no_avisa_exito[boleta]
- test_imprimir_con_error_no_avisa_exito[otro]
- test_pdf_guardado_e_impreso_usan_los_mismos_datos

## tests/test_flet_reportes_config.py (54)

- test_cada_tema_tiene_todas_las_claves_de_la_app[neutro]
- test_cada_tema_tiene_todas_las_claves_de_la_app[cerveceria]
- test_cada_tema_tiene_todas_las_claves_de_la_app[oscuro]
- test_cada_tema_tiene_todas_las_claves_de_la_app[menta]
- test_cada_tema_tiene_todas_las_claves_de_la_app[grafito]
- test_cada_tema_tiene_todas_las_claves_de_la_app[lila]
- test_seis_temas_exactos
- test_lila_conserva_los_valores_de_la_maqueta
- test_get_theme_fallback_a_lila
- test_flet_theme_no_importa_pyside
- test_guardar_y_cargar_config_con_mesa_y_oscuro
- test_prefijos_validos
- test_arranque_sin_theme_usa_lila
- test_arranque_sin_archivo_usa_lila
- test_arranque_respeta_tema_guardado
- test_reportes_totales_y_ticket_promedio
- test_reportes_rango_sin_ventas_lo_dice
- test_reportes_rango_invertido_no_consulta
- test_parse_range_vacio_es_hoy
- test_parse_range_formato_invalido
- test_reportes_muestra_ganancia_y_margen
- test_exportar_csv_escribe_ventas
- test_navegacion_a_reportes
- test_navegacion_a_configuracion
- test_ir_a_reportes_no_reconstruye_el_ticket
- test_aplicar_tema_cambia_paleta_de_main
- test_boton_tema_repinta_y_guarda
- test_cambio_de_tema_conserva_busqueda_y_ticket
- test_datepicker_se_abre_con_show_dialog
- test_dropdowns_de_configuracion_usan_on_select
- test_cambio_de_tema_conserva_busqueda_ticket_y_vista
- test_cambio_de_tema_conserva_rango_de_reportes
- test_tema_oscuro_pide_modo_oscuro
- test_ticket_nuevo_usa_prefijo_mesa_con_numero_libre_mas_bajo
- test_ticket_nuevo_prefijo_por_defecto_y_invalido
- test_boton_nuevo_ticket_crea_mesa
- test_selector_de_prefijo_tiene_nombre_accesible
- test_fecha_invalida_da_mensaje_amigable[19/11/2026]
- test_fecha_invalida_da_mensaje_amigable[hola]
- test_fecha_invalida_da_mensaje_amigable[30-02-2026]
- test_fecha_invalida_da_mensaje_amigable[01-13-2026]
- test_fecha_invalida_da_mensaje_amigable[1-5x-2026]
- test_fecha_invalida_da_mensaje_amigable[2026-11-19]
- test_fecha_invalida_en_hasta_nombra_el_campo_hasta
- test_rango_invertido_mensaje_amigable_con_las_fechas
- test_fecha_invalida_avisa_en_pantalla_y_vacia_los_resultados
- test_exportar_con_fecha_invalida_muestra_aviso_y_no_abre_selector
- test_datepicker_elegir_fecha_actualiza_el_rango
- test_boton_calendario_abre_datepicker_con_show_dialog
- test_primer_arranque_fija_tamano_inicial_de_la_ventana
- test_cambio_de_tema_conserva_ventana_maximizada
- test_cambio_de_tema_conserva_el_tamano_que_puso_la_cajera
- test_varios_cambios_de_tema_seguidos_no_tocan_la_ventana
- test_cambio_de_tema_no_toca_otros_datos_al_conservar_la_ventana

## tests/test_fmt_money_g.py (2)

- test_fmt_money_behavior
- test_fmt_money_identity

## tests/test_fotos_al.py (48)

- test_migracion_idempotente
- test_acepta_jpg_png_webp_y_guarda_jpeg[JPEG]
- test_acepta_jpg_png_webp_y_guarda_jpeg[PNG]
- test_acepta_jpg_png_webp_y_guarda_jpeg[WEBP]
- test_rechaza_lo_que_no_es_imagen_util[-vac\xedo]
- test_rechaza_lo_que_no_es_imagen_util[no soy una imagen-no es una imagen]
- test_rechaza_lo_que_no_es_imagen_util[GIF87a,\x01\xc8\x00\x81\x00\x00\xc8\x1e\x1e\x00\x00\x00\x00\x00\x00\x00\x00\x00,\x00\x00\x00\x00,\x01\xc8\x00@\x08\xff\x00\x01\x08\x1cH\xb0\xa0\xc1\x83\x08\x13*\\xc8\xb0\xa1\xc3\x87\x10#J\x9cH\xb1\xa2\xc5\x8b\x183j\xdc\xc8\xb1\xa3\xc7\x8f C\x8a\x1cI\xb2\xa4\xc9\x93(S\xaa\\xc9\xb2\xa5\xcb\x970c\xca\x9cI\xb3\xa6\xcd\x9b8s\xea\xdc\xc9\xb3\xa7\xcf\x9f@\x83\n\x1dJ\xb4\xa8\xd1\xa3H\x93*]\xca\xb4\xa9\xd3\xa7P\xa3J\x9dJ\xb5\xaa\xd5\xabX\xb3j\xdd\xca\xb5\xab\xd7\xaf`\xc3\x8a\x1dK\xb6\xac\xd9\xb3h\xd3\xaa]\xcb\xb6\xad\xdb\xb7p\xe3\xca\x9dK\xb7\xae\xdd\xbbx\xf3\xea\xdd\xcb\xb7\xaf\xdf\xbf\x80\x03\x0b\x1eL\xb8\xb0\xe1\xc3\x88\x13+^\xcc\xb8\xb1\xe3\xc7\x90#K\x9eL\xb9\xb2\xe5\xcb\x983k\xde\xcc\xb9\xb3\xe7\xcf\xa0C\x8b\x1eM\xba\xb4\xe9\xd3\xa8S\xab^\xcd\xba\xb5\xeb\xd7\xb0c\xcb\x9eM\xbb\xb6\xed\xdb\xb8s\xeb\xde\xcd\xbb\xb7\xef\xdf\xc0\x83\x0b\x1fN\xbc\xb8\xf1\xe3\xc8\x93+_\xce\xbc\xb9\xf3\xe7\xd0\xa3K\x9fN\xbd\xba\xf5\xeb\xd8\xb3k\xdf\xce\xbd\xbb\xf7\xef\xe0\xc3\x8b\x94\x1fO\xbe\xbc\xf9\xf3\xe8\xd3\xab_\xcf\xbe\xbd\xfb\xf7\xf0\xe3\xcb\x9fO\xbf\xbe\xfd\xfb\xf8\xf3\xeb\xdf\xcf\xbf\xbf\xff\xff\x00\x06(\xe0\x80\x04\x16h\xe0\x81\x08&\xa8\xe0\x82\x0c6\xe8\xe0\x83\x10F(\xe1\x84\x14Vh\xe1\x85\x18f\xa8\xe1\x86\x1cv\xe8\xe1\x87 \x86(\xe2\x88$\x96h\xe2\x89(\xa6\xa8\xe2\x8a,\xb6\xe8\xe2\x8b0\xc6(\xe3\x8c4\xd6h\xe3\x8d8\xe6\xa8\xe3\x8e<\xf6\xe8\xe3\x8f@\x06)\xe4\x90D\x16i\xe4\x91H&\xa9\xe4\x92L6\xe9\xe4\x93PF)\xe5\x94TVi\xe5\x95Xf\xb9c@\x00;-JPG, PNG o WebP]
- test_rechaza_lo_que_no_es_imagen_util[\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x01,\x00\x00\x00\xc8\x08\x02\x00\x00\x00\xdd\xbdK\x02\x00\x00\x02FIDATx\x9c\xed\xd51\x11\x000\x0c\x03\xb1\xb4@\xc2\x1fJa\x15\xc6-no es una imagen]
- test_limites_de_peso_y_dimensiones
- test_orientacion_exif_y_achica_sin_deformar
- test_hash_estable_y_un_solo_archivo
- test_transparencia_queda_sobre_blanco
- test_cambiar_y_quitar
- test_foto_compartida_no_se_borra_mientras_otro_la_usa
- test_producto_comun_no_lleva_foto
- test_producto_inexistente
- test_cajero_no_cambia_la_foto
- test_solo_lectura_bloquea_cambios_no_la_vista
- test_subida_interrumpida_no_deja_media_foto_ni_cambia_el_producto
- test_si_falla_la_base_no_queda_el_archivo_nuevo
- test_solo_hash_valido_lleva_a_un_archivo[../cerveceria]
- test_solo_hash_valido_lleva_a_un_archivo[..\\x]
- test_solo_hash_valido_lleva_a_un_archivo[aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa]
- test_solo_hash_valido_lleva_a_un_archivo[AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA]
- test_solo_hash_valido_lleva_a_un_archivo[gggggggggggggggggggggggggggggggggggggggggggggggggggggggggggggggg]
- test_solo_hash_valido_lleva_a_un_archivo[None]
- test_solo_hash_valido_lleva_a_un_archivo[5]
- test_solo_hash_valido_lleva_a_un_archivo[]
- test_api_subir_y_bajar_con_token
- test_api_rechaza_imagen_invalida_con_mensaje
- test_api_cajero_y_solo_lectura_reciben_403
- test_api_no_sale_de_la_carpeta_de_fotos[/api/fotos/..%2Fcerveceria.db]
- test_api_no_sale_de_la_carpeta_de_fotos[/api/fotos/../test.db]
- test_api_no_sale_de_la_carpeta_de_fotos[/api/fotos/000000000000000000000000000000000000000000000000000000000000000]
- test_api_no_sale_de_la_carpeta_de_fotos[/api/fotos/ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff]
- test_api_subida_demasiado_grande
- test_cliente_cachea_y_no_vuelve_a_bajar
- test_cliente_sin_red_o_sin_archivo_queda_sin_foto
- test_cliente_admin_sube_la_foto_a_la_caja_1
- test_paridad_local_y_remota
- test_respaldo_incluye_fotos_sin_recopiar
- test_csv_no_exporta_rutas_y_uno_antiguo_no_borra_la_foto
- test_tarjetas_con_y_sin_foto
- test_sin_fotos_la_tarjeta_queda_como_antes
- test_mantener_apretado_solo_para_admin
- test_productos_admin_elige_cambia_y_quita
- test_productos_imagen_mala_muestra_mensaje
- test_productos_cajero_y_solo_lectura_solo_ven

## tests/test_ganancia_reportes_h.py (2)

- test_ganancia_y_margen
- test_margen_con_total_cero

## tests/test_historial_turnos_ai.py (13)

- test_migracion_dos_veces_y_turno_antiguo_queda_null
- test_cierre_guarda_la_tarjeta
- test_lista_por_rango_de_apertura_y_orden
- test_turno_abierto_sin_esperado_ni_detalle
- test_detalle_con_movimientos_vigente_y_anulado_y_devoluciones
- test_anulacion_posterior_no_reescribe_el_cierre
- test_detalle_inexistente
- test_cajero_rechazado
- test_solo_lectura_puede_ver
- test_api_paridad_con_local
- test_api_turno_abierto_sin_dinero
- test_api_permisos_rango_y_solo_lectura
- test_ui_tabla_ciega_diferencia_roja_y_detalle

## tests/test_instalador_ap.py (5)

- test_instalador_por_usuario_sin_admin_ni_firewall
- test_instalador_nunca_borra_los_datos_del_usuario
- test_instalador_se_niega_si_mi_pos_esta_abierto
- test_version_una_sola_fuente_y_paquete_sin_desarrollo
- test_autochequeo_no_abre_la_base_fuera_de_la_carpeta_aislada

## tests/test_inventario_an.py (22)

- test_config_antigua_sin_la_clave_queda_activado
- test_apagado_venta_normal_y_por_peso_no_descuentan_ni_avisan
- test_apagado_producto_comun_sigue_vendiendose
- test_apagado_anular_y_devolver_no_mueven_stock
- test_apagado_devolucion_sin_casilla_y_anular_sin_hablar_de_stock
- test_apagar_y_prender_conserva_stock_kardex_y_compras
- test_apagado_bloquea_compras_ajustes_y_kardex_en_el_servicio
- test_apagado_bloquea_compras_ajustes_y_kardex_en_la_api
- test_apagado_productos_sin_stock_pero_con_costo
- test_prendido_productos_muestra_stock
- test_apagado_producto_nuevo_parte_en_cero
- test_apagado_lista_de_compras_escondida
- test_apagado_csv_ignora_stock_y_lo_nuevo_parte_en_cero
- test_apagado_csv_antiguo_sin_columnas_de_stock
- test_apagado_exportar_csv_no_cambia
- test_apagado_inventario_del_telefono_responde_desactivado_y_guarda_la_clave
- test_api_config_y_paridad_local_remota
- test_caja_cliente_no_puede_cambiar_el_switch
- test_switch_apagar_y_prender_piden_confirmacion
- test_solo_lectura_no_cambia_el_switch
- test_cajero_no_ve_configuracion_ni_el_switch
- test_apagado_esconde_la_pestana_compras

## tests/test_inventario_e2.py (8)

- test_inventory_snapshot_orden_categoria_y_faltantes
- test_inventory_snapshot_excluye_inactivos
- test_api_inventory_autenticacion
- test_ensure_inventory_key_estable
- test_ensure_inventory_key_regenerar
- test_inventario_page_sirve_html
- test_config_view_bloque_inventario
- test_config_view_qr_no_se_muestra_sin_src

## tests/test_inventario_i.py (3)

- test_productos_view_ver_en_telefono
- test_productos_view_qr_fallo_muestra_texto
- test_inventario_html_markers

## tests/test_licencia_t.py (47)

- test_firma_valida
- test_firma_valida_desde_texto_json
- test_payload_alterado
- test_firmada_por_otra_clave_no_vale_con_la_real
- test_archivo_corrupto_o_incompleto_nunca_lanza[{esto no es json]
- test_archivo_corrupto_o_incompleto_nunca_lanza[\xff\xfe basura]
- test_archivo_corrupto_o_incompleto_nunca_lanza[[1, 2, 3]]
- test_archivo_corrupto_o_incompleto_nunca_lanza[datos3]
- test_archivo_corrupto_o_incompleto_nunca_lanza[datos4]
- test_archivo_corrupto_o_incompleto_nunca_lanza[datos5]
- test_archivo_corrupto_o_incompleto_nunca_lanza[datos6]
- test_archivo_corrupto_o_incompleto_nunca_lanza[datos7]
- test_archivo_corrupto_o_incompleto_nunca_lanza[datos8]
- test_archivo_corrupto_o_incompleto_nunca_lanza[None]
- test_perpetua
- test_estados_por_fecha[2026-12-15-vigente-8]
- test_estados_por_fecha[2026-12-14-por_vencer-7]
- test_estados_por_fecha[2026-12-07-por_vencer-0]
- test_estados_por_fecha[2026-12-06-gracia--1]
- test_estados_por_fecha[2026-11-27-gracia--10]
- test_estados_por_fecha[2026-11-26-vencida--11]
- test_estados_formato_emisor[2026-12-15T12:00:00.123456+00:00-vigente-8]
- test_estados_formato_emisor[2026-12-08T12:00:00.123456+00:00-por_vencer-1]
- test_estados_formato_emisor[2026-11-26T12:00:00.123456+00:00-vencida--11]
- test_describir_formato_emisor_muestra_fecha
- test_formato_emisor_se_pasa_a_fecha_local
- test_mensual_sin_vencimiento_cuenta_como_vencida
- test_sin_licencia
- test_guardar_y_leer
- test_cargar_valida_guarda_copia
- test_cargar_invalida_no_guarda_nada[{roto]
- test_cargar_invalida_no_guarda_nada[None]
- test_cargar_archivo_inexistente
- test_describir_sin_licencia_no_avisa
- test_describir_invalida_no_avisa
- test_describir_vigente
- test_describir_avisa_por_vencer_y_vencida[2026-12-10-La licencia vence en 3 d\xedas.]
- test_describir_avisa_por_vencer_y_vencida[2026-12-01-La licencia est\xe1 vencida. Renu\xe9vala en Configuraci\xf3n.]
- test_describir_avisa_por_vencer_y_vencida[2026-10-01-La licencia est\xe1 vencida. Renu\xe9vala en Configuraci\xf3n.]
- test_describir_perpetua
- test_config_muestra_sin_licencia_y_carga_una
- test_config_rechaza_invalida_con_mensaje
- test_arranque_abre_siempre_y_sin_licencia_valida_queda_en_solo_lectura[None]
- test_arranque_abre_siempre_y_sin_licencia_valida_queda_en_solo_lectura[{roto]
- test_arranque_abre_siempre_y_sin_licencia_valida_queda_en_solo_lectura[{"payload": {"version": 1, "licencia_id": "LIC-TEST", "local_nombre": "Bar \\u00d1and\\u00fa", "local_rut": "76.123.456-7", "plan": "mensual", "cajas": 2, "emitida_en": "2026-12-01", "vence_en": "2000-01-01", "aviso_dias": 7, "gracia_dias": 10}, "firma": "rpWvw3GtFehCtTzG4JgQVbR745Hd7WLvlRG7-TCsWAPno7e1j4KpzRTAgw-234Ddu_amW3OSSGIUC0II4_g7Bw"}]
- test_arranque_avisa_por_vencer
- test_licencia_json_corrupto

## tests/test_licencia_u.py (10)

- test_modo_licencia_por_fecha[15-normal]
- test_modo_licencia_por_fecha[3-aviso]
- test_modo_licencia_por_fecha[0-aviso]
- test_modo_licencia_por_fecha[-10-gracia]
- test_modo_licencia_por_fecha[-11-solo_lectura]
- test_modo_licencia_casos_especiales
- test_reloj_atrasado
- test_servicios_rechazan_escritura_en_solo_lectura
- test_api_rechaza_escritura_con_403
- test_desbloqueo_al_cargar_licencia

## tests/test_lista_compras_e1.py (6)

- test_shopping_list_logic
- test_shopping_list_stock_negativo
- test_build_lista_compras_pdf_robustness
- test_reportes_view_lista_compras
- test_reportes_view_vacio
- test_reportes_view_remote

## tests/test_mesas_ak.py (36)

- test_sin_posiciones_guardadas_va_la_grilla_por_defecto
- test_posiciones_guardadas_se_respetan
- test_mesa_nueva_va_al_primer_lugar_libre_y_la_borrada_se_descarta
- test_guardar_valida_rango_forma_y_tamano[pos0-inv\xe1lido]
- test_guardar_valida_rango_forma_y_tamano[pos1-inv\xe1lido]
- test_guardar_valida_rango_forma_y_tamano[pos2-inv\xe1lido]
- test_guardar_valida_rango_forma_y_tamano[pos3-inv\xe1lido]
- test_guardar_valida_rango_forma_y_tamano[pos4-inv\xe1lido]
- test_guardar_valida_rango_forma_y_tamano[pos5-inv\xe1lido]
- test_guardar_rechaza_mesas_que_no_existen_y_no_toca_nada
- test_guardar_exige_admin_y_escritura
- test_layout_roto_en_config_vuelve_a_la_grilla
- test_arrastre_se_ajusta_a_la_grilla_y_al_rango
- test_pagina_inicial_cuatro_combinaciones[mesas-True-mesas]
- test_pagina_inicial_cuatro_combinaciones[mesas-False-productos]
- test_pagina_inicial_cuatro_combinaciones[productos-True-productos]
- test_pagina_inicial_cuatro_combinaciones[productos-False-productos]
- test_la_app_abre_segun_la_pagina_inicial[mesas-True-True]
- test_la_app_abre_segun_la_pagina_inicial[mesas-False-False]
- test_la_app_abre_segun_la_pagina_inicial[productos-True-False]
- test_la_app_abre_segun_la_pagina_inicial[productos-False-False]
- test_tras_cobrar_vuelve_a_mesas_solo_si_corresponde[mesas-Mesa 1-True]
- test_tras_cobrar_vuelve_a_mesas_solo_si_corresponde[mesas-Mostrador-False]
- test_tras_cobrar_vuelve_a_mesas_solo_si_corresponde[productos-Mesa 1-False]
- test_listado_y_diagrama_abren_la_misma_cuenta_con_el_mismo_total
- test_listado_y_diagrama_salen_de_una_sola_lectura
- test_mesas_apagadas_no_hay_pagina
- test_editor_arrastra_cambia_forma_y_guarda
- test_salir_sin_guardar_descarta
- test_cajero_no_ve_el_editor
- test_solo_lectura_ve_y_elige_pero_no_guarda
- test_api_config_expone_pagina_inicial_y_diagrama
- test_paridad_local_y_remote
- test_caja_cliente_ve_el_diagrama_de_la_caja_1_sin_editarlo
- test_caja_cliente_abre_en_mesas_y_elige_por_la_api
- test_config_view_guarda_la_pagina_inicial_y_cliente_no_la_edita

## tests/test_mesas_r.py (29)

- test_migracion_agrega_table_name_y_es_idempotente
- test_ticket_for_table_dos_veces_devuelve_el_mismo_ticket
- test_dos_mesas_distintas_tienen_tickets_distintos
- test_create_ticket_con_mesa_usa_su_nombre_y_sin_mesa_queda_como_antes
- test_al_cobrar_la_mesa_queda_libre_y_la_venta_guarda_su_mesa
- test_venta_sin_mesa_guarda_table_name_nulo
- test_borrar_el_ticket_libera_la_mesa
- test_tables_state_refleja_total_y_created_at_y_mostrador_va_al_final
- test_mostrador_se_comporta_como_una_mesa_mas
- test_tables_state_usa_las_mesas_configuradas
- test_clean_table_names_quita_vacios_duplicados_y_mostrador
- test_config_por_defecto_trae_modo_apagado_y_seis_mesas
- test_la_vista_de_configuracion_guarda_la_lista_limpia
- test_con_modo_apagado_el_estado_de_mesas_no_se_usa
- test_el_bloque_de_mesas_en_modo_cliente_solo_informa
- test_post_tickets_con_mesa_repetida_devuelve_el_ticket_existente
- test_post_tickets_sin_mesa_sigue_creando_tickets_sueltos
- test_post_tickets_con_mesa_invalida_da_400[5]
- test_post_tickets_con_mesa_invalida_da_400[]
- test_post_tickets_con_mesa_invalida_da_400[   ]
- test_post_tickets_con_mesa_invalida_da_400[valor3]
- test_get_tables_exige_token_y_devuelve_el_estado
- test_api_config_expone_las_mesas_sin_el_token
- test_paridad_local_y_remote_de_tables_state_y_ticket_for_table
- test_con_modo_mesas_la_lista_se_reemplaza_por_la_grilla
- test_tocar_una_mesa_libre_la_crea_y_la_deja_activa_y_se_ve_ocupada
- test_mesa_de_otro_dia_muestra_la_fecha_chilena
- test_al_cobrar_la_mesa_vuelve_a_libre_en_la_grilla
- test_sin_modo_mesas_la_vista_queda_como_hoy

## tests/test_migration.py (1)

- test_migration_copies_db

## tests/test_mixto_ac.py (15)

- test_mixto_valido_guarda_ambas_partes
- test_venta_no_mixta_queda_con_medio_unico
- test_mixto_invalido_se_rechaza_y_el_ticket_sigue_abierto[None]
- test_mixto_invalido_se_rechaza_y_el_ticket_sigue_abierto[0]
- test_mixto_invalido_se_rechaza_y_el_ticket_sigue_abierto[-5]
- test_mixto_invalido_se_rechaza_y_el_ticket_sigue_abierto[3000]
- test_mixto_invalido_se_rechaza_y_el_ticket_sigue_abierto[3500]
- test_suma_distinta_del_total_se_rechaza
- test_migracion_mixto_es_idempotente
- test_cierre_de_turno_suma_solo_el_efectivo
- test_reportes_separan_cada_parte_en_su_medio
- test_anular_mixta_revierte_ambas_partes
- test_solo_lectura_bloquea_el_cobro_mixto
- test_cobro_mixto_por_api
- test_pantalla_cobra_mixto_en_caja_cliente

## tests/test_modo_cliente.py (35)

- test_modo_cliente_no_abre_ni_crea_base_local
- test_modo_cliente_no_llama_a_bootstrap
- test_modo_standalone_y_server_si_preparan_la_base_local
- test_standalone_funciona_como_antes_sin_red_ni_servidor
- test_server_pide_arrancar_la_api_y_standalone_no
- test_sin_conexion_se_muestra_el_estado_y_no_se_puede_cobrar
- test_sin_conexion_el_boton_cobrar_no_abre_el_dialogo_ni_vende
- test_la_conexion_se_pierde_justo_al_confirmar_el_cobro
- test_al_volver_la_conexion_se_puede_cobrar_de_nuevo
- test_reintentar_sin_conexion_sigue_bloqueado
- test_cobrar_en_la_caja_cliente_descuenta_stock_y_usa_el_id_del_servidor
- test_el_comprobante_de_la_caja_cliente_usa_los_datos_del_servidor
- test_tarjeta_no_lleva_recibido_ni_vuelto_en_el_comprobante
- test_el_cliente_no_puede_cambiar_el_precio
- test_dos_cajas_cliente_venden_con_ids_distintos_y_stock_compartido
- test_cambio_de_tema_en_modo_cliente_reutiliza_el_backend_y_no_toca_la_base
- test_la_pestana_conexion_no_cambia_el_orden_de_las_pestanas
- test_config_muestra_el_modo_guardado_y_oculta_la_direccion_si_no_es_cliente
- test_elegir_caja_adicional_pide_la_direccion_de_la_caja_1
- test_guardar_modo_cliente_escribe_la_config_sin_pisar_el_resto
- test_modo_cliente_sin_direccion_valida_no_se_guarda[]
- test_modo_cliente_sin_direccion_valida_no_se_guarda[   ]
- test_modo_cliente_sin_direccion_valida_no_se_guarda[no es una direccion]
- test_modo_cliente_sin_direccion_valida_no_se_guarda[ftp://x]
- test_guardar_en_modo_server_no_borra_una_direccion_anterior
- test_cliente_muestra_solo_pos_y_configuracion
- test_la_caja_cliente_abre_aunque_la_caja_1_este_apagada
- test_clave_incorrecta_no_rompe_la_caja_cliente_y_no_vende
- test_la_caja_1_genera_la_clave_al_arrancar_y_queda_en_config
- test_la_clave_solo_se_muestra_en_la_caja_1
- test_guardar_en_la_caja_1_no_borra_la_clave_generada
- test_guardar_en_caja_adicional_toma_la_clave_pegada
- test_copiar_la_clave_usa_el_portapapeles_y_avisa
- test_copiar_sin_clave_avisa_y_no_toca_el_portapapeles
- test_el_boton_de_copiar_tiene_nombre_accesible

## tests/test_movimientos_caja_ag.py (28)

- test_entrada_y_salida_con_motivo_en_el_turno_propio
- test_cajero_registra_en_su_turno_no_en_el_del_admin
- test_sin_turno_se_rechaza
- test_motivo_vacio_monto_o_tipo_invalido[entrada-1000-]
- test_motivo_vacio_monto_o_tipo_invalido[entrada-1000-   ]
- test_motivo_vacio_monto_o_tipo_invalido[salida-1000-None]
- test_motivo_vacio_monto_o_tipo_invalido[entrada-0-x]
- test_motivo_vacio_monto_o_tipo_invalido[salida--5-x]
- test_motivo_vacio_monto_o_tipo_invalido[entrada-10.5-x]
- test_motivo_vacio_monto_o_tipo_invalido[entrada-1000-x]
- test_motivo_vacio_monto_o_tipo_invalido[entrada-True-x]
- test_motivo_vacio_monto_o_tipo_invalido[retiro-1000-x]
- test_cierre_con_movimientos_cuadra_en_cero
- test_tarjeta_no_cambia
- test_anulado_no_afecta_el_esperado_y_queda_quien_y_cuando
- test_cajero_no_anula
- test_turno_cerrado_no_se_anula_y_se_corrige_en_el_siguiente
- test_anular_inexistente
- test_no_aparecen_en_reportes_ni_csv
- test_solo_lectura_bloquea_registrar_y_anular
- test_migracion_con_datos_existentes
- test_api_paridad_con_local
- test_api_usa_el_turno_de_la_caja_que_llama
- test_api_errores_y_permisos
- test_ui_registra_lista_y_anula_sin_mostrar_esperado
- test_ui_cajero_no_ve_anular_y_solo_lectura_deshabilita
- test_ui_cierre_muestra_movimientos
- test_pos_tiene_boton_movimiento_de_caja

## tests/test_packs_at.py (38)

- test_admin_crea_y_obtiene_receta_de_pack
- test_costo_pack_suma_componentes
- test_disponibilidad_pack
- test_validar_disponibilidad_venta
- test_no_pack_no_receta
- test_comun_no_es_componente
- test_venta_pack_descuenta_componentes_y_snapshot
- test_anular_venta_pack_devuelve_componentes
- test_devolucion_parcial_pack_devuelve_proporcion
- test_pack_no_puede_ser_componente_de_otro_pack
- test_componente_no_puede_ser_elligible_mismo_pack
- test_cantidad_minima_en_receta
- test_pack_con_componente_por_peso
- test_pack_con_componente_por_peso_ya_ventas
- test_venta_pack_genera_kardex_y_ganancia
- test_cambio_receta_despues_venta_no_reescribe_ventas_viejas
- test_pack_con_inventario_apagado
- test_venta_pack_avisa_cuando_componente_falta
- test_marcar_pack_y_quitar
- test_quitar_receta_pack
- test_cajero_no_crea_receta
- test_solo_lectura_bloquea_escritura_de_receta
- test_pack_cobra_su_envase_y_no_el_de_sus_componentes
- test_comun_y_componente_no_pueden_ser_pack
- test_receta_rechaza_entradas_invalidas
- test_costo_con_componente_por_peso_usa_precio_por_kilo
- test_kardex_de_componente_muestra_venta_pack
- test_reporte_no_cuenta_doble_y_devolucion_cierra_exacto
- test_inventario_apagado_anular_no_mueve_componentes
- test_compra_y_ajuste_rechazan_pack
- test_csv_viejo_conserva_receta_y_export_sin_columnas_nuevas
- test_pack_con_descuento_y_cuenta_dividida
- test_migracion_desde_base_v4
- test_remota_receta_disponibilidad_y_venta_por_api
- test_remota_cajero_no_edita_receta_y_solo_lectura_403
- test_pos_encuentra_pack_por_codigo_y_aviso_nombra_componente
- test_ui_admin_crea_pack_con_componentes
- test_ui_cajero_y_solo_lectura_ven_pero_no_editan

## tests/test_precios_clp.py (17)

- test_formato_chileno[0-$0]
- test_formato_chileno[500-$500]
- test_formato_chileno[1000-$1.000]
- test_formato_chileno[1234567-$1.234.567]
- test_parseo_de_las_tres_formas[1000]
- test_parseo_de_las_tres_formas[1.000]
- test_parseo_de_las_tres_formas[$1.000]
- test_parseo_de_las_tres_formas[ $1.000 ]
- test_parseo_invalido_es_none[]
- test_parseo_invalido_es_none[None]
- test_parseo_invalido_es_none[abc]
- test_parseo_invalido_es_none[10a]
- test_producto_guarda_el_mismo_valor_con_cualquier_forma[1000]
- test_producto_guarda_el_mismo_valor_con_cualquier_forma[1.000]
- test_producto_guarda_el_mismo_valor_con_cualquier_forma[$1.000]
- test_editar_producto_muestra_precio_en_formato_y_lo_conserva
- test_cierre_de_turno_acepta_formato_y_muestra_montos_chilenos

## tests/test_product_service.py (8)

- test_delete_product_sin_uso_se_borra_fisicamente
- test_delete_product_con_ventas_lanza_value_error
- test_delete_product_en_ticket_abierto_lanza_value_error
- test_desactivar_producto_marca_is_active_en_cero
- test_list_products_no_devuelve_inactivos_por_defecto
- test_list_products_incluir_inactivos_true_si_los_devuelve
- test_desactivar_producto_inexistente_lanza_value_error
- test_desactivar_producto_conserva_historial_de_ventas

## tests/test_producto_comun_q.py (22)

- test_add_common_item_con_ticket_inexistente_lanza_value_error
- test_ruta_exige_token
- test_ruta_ticket_inexistente_da_404
- test_ruta_cantidad_o_precio_invalidos_dan_400[cuerpo0]
- test_ruta_cantidad_o_precio_invalidos_dan_400[cuerpo1]
- test_ruta_cantidad_o_precio_invalidos_dan_400[cuerpo2]
- test_ruta_cantidad_o_precio_invalidos_dan_400[cuerpo3]
- test_ruta_carrera_ticket_borrado_tras_el_chequeo_da_409
- test_ruta_crea_el_item_con_su_display_name[Mani-Mani (Producto com\xfan)]
- test_ruta_crea_el_item_con_su_display_name[None-Producto com\xfan]
- test_ruta_crea_el_item_con_su_display_name[  -Producto com\xfan]
- test_paridad_local_y_remote_de_add_common_item
- test_dialogo_con_costo_manda_ganancia_precio_menos_costo
- test_dialogo_sin_costo_manda_ganancia_cero
- test_dialogo_invalido_muestra_el_error_dentro_y_no_llama_al_backend[1---precio]
- test_dialogo_invalido_muestra_el_error_dentro_y_no_llama_al_backend[1-0--precio]
- test_dialogo_invalido_muestra_el_error_dentro_y_no_llama_al_backend[0-1000--cantidad]
- test_dialogo_invalido_muestra_el_error_dentro_y_no_llama_al_backend[abc-1000--cantidad]
- test_dialogo_invalido_muestra_el_error_dentro_y_no_llama_al_backend[1-1000-xyz-costo]
- test_dialogo_trae_la_ayuda_y_la_cantidad_parte_en_1
- test_dialogo_sin_conexion_avisa_sin_excepciones
- test_ticket_con_item_comun_cobrado_suma_su_ganancia_al_summary

## tests/test_qa_fixes.py (14)

- test_g1_codigo_exacto_gana_a_codigo_que_lo_contiene
- test_g1_sin_coincidencia_exacta_devuelve_none
- test_g1_add_item_by_search_no_usa_cand0_ciegamente
- test_m7_crear_con_barcode_repetido_lanza_valueerror_en_espanol
- test_m7_editar_con_barcode_repetido_lanza_valueerror_en_espanol
- test_m7_no_lanza_error_al_editar_conservando_su_propio_barcode
- test_m5_load_data_avisa_si_desde_mayor_que_hasta
- test_g3_add_item_devuelve_linea_que_luego_se_puede_editar
- test_g4_remove_item_borra_solo_la_linea_pedida
- test_g4_pos_actions_no_vacia_sin_confirmacion
- test_g4_columna_x_usa_el_camino_con_confirmacion
- test_g2_supr_solo_actua_con_foco_en_tabla
- test_grafito_primario_se_distingue_del_fondo_y_texto_legible
- test_m6_modern_date_edit_no_tiene_blanco_fijo

## tests/test_redondeo_aj.py (33)

- test_tabla_completa_0_a_9[0-0]
- test_tabla_completa_0_a_9[1--1]
- test_tabla_completa_0_a_9[2--2]
- test_tabla_completa_0_a_9[3--3]
- test_tabla_completa_0_a_9[4--4]
- test_tabla_completa_0_a_9[5--5]
- test_tabla_completa_0_a_9[6-4]
- test_tabla_completa_0_a_9[7-3]
- test_tabla_completa_0_a_9[8-2]
- test_tabla_completa_0_a_9[9-1]
- test_ejemplos_del_enunciado
- test_por_defecto_legal_y_sin_redondeo_cobra_exacto
- test_descuento_antes_del_redondeo
- test_medios_que_no_redondean[credito]
- test_medios_que_no_redondean[debito]
- test_medios_que_no_redondean[transferencia]
- test_medios_que_no_redondean[fiado]
- test_medios_que_no_redondean[mixto]
- test_peso_y_producto_comun
- test_cierre_e_historial_usan_lo_cobrado
- test_reportes_y_csv_sin_doble_conteo
- test_devolucion_por_partes_cierra_exacto[637--1-esperados0]
- test_devolucion_por_partes_cierra_exacto[979-3-esperados1]
- test_devolucion_varias_lineas_peso_y_descuento
- test_anulacion_no_deja_residuo
- test_comprobante_muestra_redondeo_con_signo_y_vuelto
- test_vista_previa_del_cobro
- test_dte_va_por_las_lineas_y_las_notas_suman_la_boleta
- test_api_config_y_paridad_con_local
- test_api_sin_redondeo_lo_decide_la_caja_1
- test_api_solo_lectura_bloquea
- test_pantalla_cobra_redondeado_en_caja_cliente
- test_migracion_dos_veces_deja_lo_viejo_en_cero

## tests/test_report_service.py (4)

- test_summary_calcula_ingresos_ganancia_tickets_y_promedio
- test_summary_sin_ventas_en_rango_no_divide_por_cero
- test_summary_tickets_coincide_con_ventas_del_dia
- test_summary_usa_gain_per_unit_para_producto_comun

## tests/test_reportes_cliente_5_2.py (46)

- test_api_reports_summary_and_sales
- test_api_reports_sin_clave_o_clave_mala_da_401[/api/reports/summary]
- test_api_reports_sin_clave_o_clave_mala_da_401[/api/reports/sales]
- test_api_reports_sin_clave_o_clave_mala_da_401[/api/reports/top-products]
- test_api_reports_fechas_invalidas_dan_400[-/api/reports/summary]
- test_api_reports_fechas_invalidas_dan_400[-/api/reports/sales]
- test_api_reports_fechas_invalidas_dan_400[-/api/reports/top-products]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-30-/api/reports/summary]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-30-/api/reports/sales]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-30-/api/reports/top-products]
- test_api_reports_fechas_invalidas_dan_400[?to=2026-11-01-/api/reports/summary]
- test_api_reports_fechas_invalidas_dan_400[?to=2026-11-01-/api/reports/sales]
- test_api_reports_fechas_invalidas_dan_400[?to=2026-11-01-/api/reports/top-products]
- test_api_reports_fechas_invalidas_dan_400[?from=&to=-/api/reports/summary]
- test_api_reports_fechas_invalidas_dan_400[?from=&to=-/api/reports/sales]
- test_api_reports_fechas_invalidas_dan_400[?from=&to=-/api/reports/top-products]
- test_api_reports_fechas_invalidas_dan_400[?from=30/11/2026&to=2026-12-01-/api/reports/summary]
- test_api_reports_fechas_invalidas_dan_400[?from=30/11/2026&to=2026-12-01-/api/reports/sales]
- test_api_reports_fechas_invalidas_dan_400[?from=30/11/2026&to=2026-12-01-/api/reports/top-products]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-01&to=2026-11-31-/api/reports/summary]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-01&to=2026-11-31-/api/reports/sales]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-01&to=2026-11-31-/api/reports/top-products]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-1-5&to=2026-11-30-/api/reports/summary]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-1-5&to=2026-11-30-/api/reports/sales]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-1-5&to=2026-11-30-/api/reports/top-products]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-30&to=2026-11-01-/api/reports/summary]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-30&to=2026-11-01-/api/reports/sales]
- test_api_reports_fechas_invalidas_dan_400[?from=2026-11-30&to=2026-11-01-/api/reports/top-products]
- test_api_top_products_limit_invalido_da_400[abc]
- test_api_top_products_limit_invalido_da_400[]
- test_api_top_products_limit_invalido_da_400[0]
- test_api_top_products_limit_invalido_da_400[-1]
- test_api_top_products_limit_invalido_da_400[51]
- test_api_top_products_limit_invalido_da_400[1.5]
- test_api_top_products_limit_en_los_bordes_es_valido[1]
- test_api_top_products_limit_en_los_bordes_es_valido[50]
- test_backend_parity
- test_reportes_view_renders_data
- test_reportes_view_sin_conexion
- test_reportes_view_exporta_csv_por_el_backend
- test_reportes_view_exportar_sin_conexion_avisa_y_no_escribe
- test_cliente_muestra_reportes_y_oculta_productos
- test_config_view_client_mode_business_read_only
- test_config_view_client_mode_sin_conexion
- test_config_view_client_mode_guardar_no_toca_los_datos_del_negocio
- test_config_view_modo_local_no_cambia

## tests/test_reportes_n.py (7)

- test_add_item_en_ticket_inexistente_lanza_value_error
- test_ruta_items_responde_201_normal_y_409_si_add_item_falla
- test_venta_legada_se_congela_con_el_costo_de_ese_momento
- test_venta_nueva_a_precio_de_costo_mantiene_ganancia_cero
- test_item_comun_legado_conserva_su_ganancia_guardada
- test_migracion_de_congelado_corre_una_sola_vez
- test_top_productos_no_funde_items_comunes_con_nombres_distintos

## tests/test_restaurar_ao.py (19)

- test_restaura_datos_y_fotos_y_bloquea_hasta_reiniciar
- test_respaldo_previo_permite_volver
- test_fotos_existentes_no_se_recopian_y_faltantes_no_fallan
- test_archivo_ajeno_se_rechaza[hola, no soy una base-El archivo no es un respaldo de Mi POS.]
- test_archivo_ajeno_se_rechaza[-El archivo no es un respaldo de Mi POS.]
- test_sqlite_ajena_se_rechaza
- test_truncado_y_corrupto_se_rechazan
- test_version_mas_nueva_se_rechaza
- test_base_vieja_se_migra_en_la_copia
- test_corte_a_mitad_deja_la_base_anterior
- test_si_falla_el_respaldo_previo_no_restaura
- test_respaldo_previo_copia_tal_cual_aunque_este_danada
- test_turno_abierto_bloquea
- test_cajero_bloquea
- test_solo_lectura_bloquea
- test_caja_cliente_no_restaura
- test_paridad_local_remota_cliente_no_puede
- test_config_lista_confirma_y_restaura
- test_config_turno_abierto_avisa_sin_dialogo

## tests/test_sales_service.py (5)

- test_cobrar_ticket_convierte_ticket_en_venta_coherente
- test_cobrar_ticket_ticket_inexistente_lanza_value_error
- test_cobrar_ticket_sin_items_lanza_value_error
- test_cobrar_ticket_permite_stock_negativo_y_avisa
- test_cobrar_ticket_producto_comun_no_descuenta_stock

## tests/test_seguridad_5_1b.py (5)

- test_intentos_fallidos_registran_ip_metodo_ruta_sin_filtrar_claves
- test_requests_correctas_no_se_registran
- test_error_de_escritura_en_log_no_bota_request_401
- test_modo_cliente_campo_clave_tiene_password_true
- test_modo_servidor_clave_enmascarada_y_copia_completa

## tests/test_shouldfix_auditoria.py (10)

- test_migracion_agrega_display_name_a_sale_items
- test_la_migracion_es_idempotente
- test_producto_comun_vendido_con_nombre_propio_llega_al_comprobante
- test_producto_regular_sigue_con_su_nombre_de_catalogo
- test_ganancia_congelada_y_venta_nueva_usa_el_costo_nuevo
- test_producto_comun_conserva_la_ganancia_que_trae_el_ticket
- test_csv_round_trip_exacto_con_emoji_euro_y_enie
- test_csv_antiguo_escrito_a_mano_en_latin1_se_importa
- test_cliente_sin_conexion_el_buscador_dice_sin_conexion
- test_local_sin_coincidencias_sigue_diciendo_sin_resultados

## tests/test_theme.py (4)

- test_every_preset_has_all_keys
- test_primary_text_contrast_is_at_least_4_5
- test_inputs_text_contrast_is_at_least_4_5
- test_default_theme_exists

## tests/test_ticket_service.py (7)

- test_add_item_acumula_cantidad_en_una_sola_linea
- test_update_item_qty_a_cero_elimina_la_linea
- test_update_item_qty_negativa_tambien_elimina_la_linea
- test_add_item_cantidad_invalida_lanza_value_error
- test_add_item_precio_negativo_lanza_value_error
- test_add_common_item_cantidad_invalida_lanza_value_error
- test_add_common_item_precio_cero_lanza_value_error

## tests/test_turno_ui.py (3)

- test_turno_pide_fondo_inicial_al_entrar
- test_cierre_turno_dialog_muestra_conteo_ciego
- test_pos_muestra_boton_cerrar_turno_que_abre_conteo_ciego

## tests/test_turnos_ar.py (12)

- test_caja1_y_dos_clientes_con_turnos_simultaneos_y_cierres_exactos
- test_mismo_usuario_en_dos_cajas_no_mezcla_turnos
- test_operaciones_quedan_en_el_turno_de_su_caja
- test_cliente_sin_turno_no_usa_el_de_otra_caja
- test_x_caja_nombre_no_decide_el_turno
- test_caja_sin_cupo_o_id_invalido_no_abre_turno
- test_sin_conexion_no_abre_turno_ni_toca_la_base_local
- test_solo_lectura_bloquea_abrir_cobrar_y_cerrar
- test_cierre_remoto_ciego_por_api
- test_renombrar_caja_con_turno_abierto_no_lo_pierde
- test_paridad_local_y_remota
- test_migracion_idempotente_desde_v2_sin_reescribir_historicos

## tests/test_usuarios_w.py (33)

- test_crear_admin_inicial
- test_primer_admin_aun_en_solo_lectura
- test_pin_invalido[123]
- test_pin_invalido[1234567]
- test_pin_invalido[abcd]
- test_pin_invalido[]
- test_pin_invalido[12 4]
- test_pin_correcto_e_incorrecto
- test_hash_no_contiene_el_pin_y_usa_sal
- test_cajero_no_anula_en_servicio
- test_cajero_no_anula_por_api
- test_cajero_no_ve_ganancia
- test_venta_guarda_user_id_y_reporte_muestra_quien
- test_venta_antigua_queda_sin_usuario
- test_sin_sesion_no_se_vende
- test_ultimo_admin_protegido
- test_cajero_no_gestiona_usuarios
- test_usuario_desactivado_no_entra
- test_solo_lectura_bloquea_tambien_al_admin
- test_cobro_remoto_guarda_usuario
- test_ui_sin_usuarios_pide_crear_admin
- test_ui_sin_sesion_pide_login
- test_ui_cajero_no_ve_reportes_ni_configuracion
- test_login_de_caja_cliente_permite_corregir_la_conexion
- test_conexion_invalida_no_se_guarda
- test_sin_sesion_el_resto_de_configuracion_sigue_bloqueado
- test_caja_1_no_ofrece_ni_acepta_cambiar_conexion_sin_sesion
- test_dialogo_se_limpia_del_overlay
- test_ui_crear_administrador_cierra_el_dialogo
- test_ui_login_cierra_el_dialogo
- test_list_users_ordena_admins_primero_y_alfabetico
- test_cajero_no_anula_en_servicio_con_turno
- test_venta_guarda_user_id_y_turno_id

## tests/test_venta_peso_ae.py (65)

- test_total_por_peso_redondeo_comercial[350-9990-3497]
- test_total_por_peso_redondeo_comercial[500-9990-4995]
- test_total_por_peso_redondeo_comercial[1000-9990-9990]
- test_total_por_peso_redondeo_comercial[1-499-0]
- test_total_por_peso_redondeo_comercial[1-500-1]
- test_total_por_peso_redondeo_comercial[2500-1290-3225]
- test_total_por_peso_redondeo_comercial[0-9990-0]
- test_total_por_unidad_no_cambia
- test_sql_y_python_calculan_igual
- test_parse_peso_acepta_gramos_o_kilos[350-350]
- test_parse_peso_acepta_gramos_o_kilos[0,350-350]
- test_parse_peso_acepta_gramos_o_kilos[0.350-350]
- test_parse_peso_acepta_gramos_o_kilos[0,35-350]
- test_parse_peso_acepta_gramos_o_kilos[1,5-1500]
- test_parse_peso_acepta_gramos_o_kilos[1.500-1500]
- test_parse_peso_acepta_gramos_o_kilos[2kg-2000]
- test_parse_peso_acepta_gramos_o_kilos[0,35 kg-350]
- test_parse_peso_acepta_gramos_o_kilos[350 g-350]
- test_parse_peso_acepta_gramos_o_kilos[  125  -125]
- test_parse_peso_acepta_gramos_o_kilos[-None]
- test_parse_peso_acepta_gramos_o_kilos[None-None]
- test_parse_peso_invalido[abc]
- test_parse_peso_invalido[1,2,3]
- test_parse_peso_invalido[0,3505]
- test_parse_peso_invalido[-350]
- test_parse_peso_invalido[1.5.0]
- test_parse_peso_invalido[12x]
- test_parse_kilos_del_formulario[2,5-2500]
- test_parse_kilos_del_formulario[2.5-2500]
- test_parse_kilos_del_formulario[2-2000]
- test_parse_kilos_del_formulario[0,001-1]
- test_parse_kilos_del_formulario[-None]
- test_formatos_kg
- test_resumen_de_cantidades_no_mezcla_unidades_con_kilos
- test_modo_invalido
- test_migracion_base_antigua_queda_por_unidad_y_es_idempotente
- test_reconstruccion_ab_conserva_sale_mode_si_ya_existe
- test_crear_producto_por_peso_guarda_kilos_y_gramos
- test_vender_350_g_a_9990_el_kilo_cobra_3497
- test_350_g_mas_150_g_quedan_en_una_linea_de_0_500_kg
- test_stock_baja_en_gramos_y_vuelve_exacto_al_anular
- test_producto_por_unidad_sigue_vendiendo_como_antes
- test_ticket_mixto_unidad_y_peso
- test_ajuste_de_peso_nunca_queda_negativo
- test_snapshot_cambiar_el_producto_no_reescribe_ventas_ni_lineas
- test_ganancia_por_peso_usa_costo_por_kilo_y_queda_congelada
- test_top_productos_separa_unidades_de_kilos
- test_fiado_y_mixto_con_peso_cobran_el_mismo_total[fiado]
- test_fiado_y_mixto_con_peso_cobran_el_mismo_total[mixto]
- test_cierre_de_turno_cuenta_la_venta_por_peso_en_efectivo
- test_aviso_de_stock_negativo_por_peso
- test_lista_de_compras_e_inventario_traen_modo
- test_csv_nuevo_exporta_modo_y_vuelve_a_importarse
- test_csv_antiguo_sin_modo_importa_por_unidad
- test_csv_sin_cabecera_y_modo_invalido
- test_api_multicaja_con_producto_por_peso
- test_caja_cliente_vende_por_peso_con_el_cliente_de_la_api
- test_dte_envia_kilos_con_tres_decimales
- test_comprobante_muestra_kilos_y_precio_por_kilo
- test_peso_preview_del_dialogo
- test_pos_buscar_producto_por_peso_abre_dialogo_y_suma_en_la_linea
- test_pos_producto_por_unidad_se_agrega_directo
- test_formulario_producto_por_peso_guarda_gramos
- test_formulario_stock_en_kilos_invalido_no_guarda
- test_helpers_del_formulario

## tests/test_ventas_dia_p.py (15)

- test_fmt_fecha_con_fecha_sola
- test_fmt_fecha_con_datetime_con_segundos
- test_fmt_fecha_vacio_da_cadena_vacia[None]
- test_fmt_fecha_vacio_da_cadena_vacia[]
- test_fmt_fecha_ilegible_vuelve_tal_cual
- test_reportes_convierte_la_entrada_chilena_a_iso_para_el_backend
- test_reportes_entrada_invalida_muestra_el_mensaje_en_formato_chileno
- test_reportes_rotulos_en_formato_chileno
- test_botones_de_rango_estan_sobre_los_campos_de_fecha
- test_boton_de_rango_fija_desde_hasta_y_recarga[btn_hoy-<lambda>]
- test_boton_de_rango_fija_desde_hasta_y_recarga[btn_7dias-<lambda>]
- test_boton_de_rango_fija_desde_hasta_y_recarga[btn_mes-<lambda>]
- test_indicador_del_dia_muestra_total_y_ventas
- test_indicador_sin_conexion_no_bloquea_la_venta
- test_indicador_se_vuelve_a_pedir_tras_un_cobro
