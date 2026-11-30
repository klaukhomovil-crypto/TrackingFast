if st.session_state.guias_db:
    st.markdown(
        """
        <style>
        [data-testid="stDataFrame"] [role="columnheader"] > div,
        [data-testid="stDataFrame"] [role="gridcell"] > div {
            justify-content: center !important;
            text-align: center !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    df = pd.DataFrame.from_dict(st.session_state.guias_db, orient="index")
    df.index.name = "Número de Guía (AWB)"
    df_tabla = df.reset_index()

    def estilo_estado(val):
        texto = str(val).lower()
        if "entregado" in texto:
            return "background-color: #dcfce7; color: #166534; font-weight: 700;"
        if "tránsito" in texto or "transito" in texto:
            return "background-color: #dbeafe; color: #1e40af; font-weight: 700;"
        if "recibido" in texto:
            return "background-color: #fef9c3; color: #854d0e; font-weight: 700;"
        if "pendiente" in texto or "sin consultar" in texto:
            return "color: #6b7280; font-style: italic;"
        return ""

    styled_df = df_tabla.style.map(estilo_estado, subset=["Estado"])

    st.dataframe(
        styled_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Número de Guía (AWB)": st.column_config.TextColumn("Número de Guía (AWB)"),
            "Estado": st.column_config.TextColumn("Estado"),
            "Origen": st.column_config.TextColumn("Origen"),
            "Destino": st.column_config.TextColumn("Destino"),
            "Vuelos": st.column_config.TextColumn("Vuelos"),
            "ETD": st.column_config.TextColumn("ETD"),
            "ETA": st.column_config.TextColumn("ETA"),
            "Piezas": st.column_config.TextColumn("Piezas"),
            "Última Consulta": st.column_config.TextColumn("Última Consulta"),
        },
    )
