def generar_imagen_tabla_bytes(df_tabla: pd.DataFrame, titulo: str) -> bytes:
    renombres = {
        "Número de Guía (AWB)": "Guía AWB",
        "Vuelos": "Vuelo",
        "ETD": "Salida (ETD)",
        "ETA": "Llegada (ETA)",
    }
    df_img = df_tabla.rename(columns=renombres).copy()

    for col in df_img.columns:
        df_img[col] = df_img[col].astype(str).apply(_limpiar_emojis_para_imagen)

    columnas = [_limpiar_emojis_para_imagen(str(c)) for c in df_img.columns]
    filas = df_img.values.tolist() if not df_img.empty else [["Sin datos"] * len(columnas)]

    # Pesos proporcionales para que Guía AWB, ETD, ETA y Última Consulta no se recorten
    pesos_base = {
        "Guía AWB": 1.45,
        "Estado": 1.15,
        "Origen": 0.80,
        "Destino": 0.85,
        "Vuelo": 0.95,
        "Salida (ETD)": 1.75,
        "Llegada (ETA)": 1.75,
        "Piezas": 0.75,
        "Última Consulta": 1.25,
    }
    pesos = [pesos_base.get(c, 1.15) for c in columnas]
    total_peso = sum(pesos)
    col_widths = [p / total_peso for p in pesos]

    n_filas = len(filas)
    fig_ancho = 14.5
    fig_alto = min(max(1.35 + n_filas * 0.55, 2.4), 15.0)

    fig, ax = plt.subplots(figsize=(fig_ancho, fig_alto), dpi=200)
    ax.set_axis_off()

    # Título pegado a la parte superior de la tabla
    ax.text(
        0.0,
        0.96,
        _limpiar_emojis_para_imagen(titulo),
        transform=ax.transAxes,
        fontsize=13,
        fontweight="bold",
        color="#111827",
        va="top",
        ha="left",
    )

    alto_tabla = min(0.84, 0.24 + n_filas * 0.14)
    tabla = ax.table(
        cellText=filas,
        colLabels=columnas,
        colWidths=col_widths,
        bbox=[0.0, 0.90 - alto_tabla, 1.0, alto_tabla],
        cellLoc="left",
    )
    tabla.auto_set_font_size(False)

    # Altura de fila proporcional (encabezado + filas de datos)
    total_filas_visuales = n_filas + 1
    alto_celda = 1.0 / total_filas_visuales

    for (fila_idx, col_idx), celda in tabla.get_celld().items():
        celda.set_edgecolor("#CBD5E1")
        celda.set_linewidth(0.8)
        celda.set_height(alto_celda)
        celda.PAD = 0.035

        if fila_idx == 0:
            celda.set_facecolor("#1E293B")
            celda.set_text_props(color="white", fontweight="bold", fontsize=9.5)
            celda.get_text().set_ha("center" if columnas[col_idx] == "Piezas" else "left")
            celda.get_text().set_va("center")
        else:
            celda.set_facecolor("#FFFFFF" if fila_idx % 2 == 1 else "#F8FAFC")
            celda.set_text_props(color="#0F172A", fontsize=9.2)
            es_centrada = columnas[col_idx] in ("Origen", "Destino", "Piezas", "Última Consulta")
            celda.get_text().set_ha("center" if es_centrada else "left")
            celda.get_text().set_va("center")

    buffer = BytesIO()
    plt.savefig(
        buffer,
        format="png",
        bbox_inches="tight",
        pad_inches=0.18,
        dpi=200,
        facecolor="white",
    )
    plt.close(fig)
    buffer.seek(0)
    return buffer.getvalue()
