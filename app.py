import os
import re
import subprocess
import sys
import time
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import matplotlib.pyplot as plt
import pandas as pd
import requests
import streamlit as st
from playwright.sync_api import sync_playwright

st.set_page_config(page_title="Rastreador LATAM Cargo - Oficial", layout="wide")


# --- INSTALACIÓN AUTOMÁTICA DE PLAYWRIGHT PARA STREAMLIT CLOUD ---
@st.cache_resource
def instalar_playwright():
    try:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=True,
        )
    except Exception as e:
        print(f"Error instalando navegador: {e}")


instalar_playwright()

# --- CONFIGURACIÓN DE ALERTAS (TELEGRAM) ---
CAMPOS_MONITOREADOS = ["Estado", "Origen", "Destino", "Vuelos", "ETD", "ETA", "Piezas"]


def _hora_actual_lima():
    try:
        zona_horaria = ZoneInfo("America/Lima")
        return datetime.now(zona_horaria).strftime("%H:%M:%S")
    except Exception:
        return datetime.now().strftime("%H:%M:%S")


def _timestamp_archivo_lima():
    try:
        return datetime.now(ZoneInfo("America/Lima")).strftime("%Y%m%d_%H%M")
    except Exception:
        return datetime.now().strftime("%Y%m%d_%H%M")


def generar_excel_bytes(
    df_guias: pd.DataFrame, df_alertas: pd.DataFrame | None = None
) -> bytes:
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df_guias.to_excel(writer, sheet_name="Guias", index=False)
        if df_alertas is not None and not df_alertas.empty:
            df_alertas.to_excel(writer, sheet_name="Historial_Alertas", index=False)
    buffer.seek(0)
    return buffer.getvalue()


def _limpiar_emojis_para_imagen(texto: str) -> str:
    return re.sub(r"[^\x00-\x7F\u00C0-\u024F\s\-\:\→\(\)\/]", "", texto).strip()


def generar_imagen_tabla_bytes(df_tabla: pd.DataFrame, titulo: str) -> bytes:
    df_img = df_tabla.copy()
    for col in df_img.columns:
        df_img[col] = df_img[col].astype(str).apply(_limpiar_emojis_para_imagen)

    filas = df_img.values.tolist()
    columnas = [_limpiar_emojis_para_imagen(str(c)) for c in df_img.columns]

    n_filas = max(len(filas), 1)
    alto = min(max(2.2 + n_filas * 0.42, 3.0), 14.0)
    ancho = max(11.0, len(columnas) * 1.45)

    fig, ax = plt.subplots(figsize=(ancho, alto), dpi=180)
    ax.axis("off")
    ax.set_title(
        _limpiar_emojis_para_imagen(titulo),
        fontsize=12,
        fontweight="bold",
        loc="left",
        pad=12,
    )

    tabla = ax.table(
        cellText=filas if filas else [["Sin datos"] * len(columnas)],
        colLabels=columnas,
        loc="center",
        cellLoc="left",
    )
    tabla.auto_set_font_size(False)
    tabla.set_fontsize(8.5)
    tabla.scale(1, 1.35)

    for (fila_idx, col_idx), celda in tabla.get_celld().items():
        celda.set_edgecolor("#D0D7DE")
        if fila_idx == 0:
            celda.set_facecolor("#1F2937")
            celda.set_text_props(color="white", fontweight="bold")
        elif fila_idx % 2 == 0:
            celda.set_facecolor("#F6F8FA")

    buffer = BytesIO()
    plt.savefig(buffer, format="png", bbox_inches="tight", dpi=180)
    plt.close(fig)
    buffer.seek(0)
    return buffer.getvalue()


def _obtener_credenciales_telegram():
    try:
        secrets = st.secrets
    except Exception:
        secrets = {}
    token = secrets.get("TELEGRAM_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", ""))
    chat_id = secrets.get("TELEGRAM_CHAT_ID", os.getenv("TELEGRAM_CHAT_ID", ""))
    return token, chat_id


def enviar_alerta_telegram(
    bot_token: str,
    chat_id: str,
    guia: str,
    cambios: dict,
    datos_actuales: dict,
):
    token = (bot_token or "").strip()
    destino = (chat_id or "").strip()
    if not (token and destino):
        return False, "Falta Bot Token o Chat ID."

    lineas_cambios = [
        f"• {campo}: {anterior} → {nuevo}"
        for campo, (anterior, nuevo) in cambios.items()
    ]
    cuerpo = (
        f"📦 Alerta LATAM Cargo - Guía {guia}\n"
        f"Se detectaron cambios:\n"
        + "\n".join(lineas_cambios)
        + f"\n\nRuta: {datos_actuales.get('Origen')} → {datos_actuales.get('Destino')}"
        + f"\nVuelo: {datos_actuales.get('Vuelos')} | Hora: {datos_actuales.get('Última Consulta')}"
    )

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={"chat_id": destino, "text": cuerpo},
            timeout=10,
        )
        data = resp.json()
        if resp.ok and data.get("ok"):
            return True, str(data["result"]["message_id"])
        return False, data.get("description", f"HTTP {resp.status_code}")
    except Exception as e:
        return False, str(e)


def procesar_actualizacion_con_alertas(
    nuevos_datos: dict,
    alertas_activas: bool,
    bot_token: str,
    chat_id: str,
):
    if "ultimo_snapshot_guias" not in st.session_state:
        st.session_state.ultimo_snapshot_guias = {}
    if "historial_alertas" not in st.session_state:
        st.session_state.historial_alertas = []

    for guia, datos_nuevos in nuevos_datos.items():
        snapshot_previo = st.session_state.ultimo_snapshot_guias.get(guia)

        if snapshot_previo is not None:
            cambios = {}
            for campo in CAMPOS_MONITOREADOS:
                val_antes = snapshot_previo.get(campo)
                val_ahora = datos_nuevos.get(campo)
                if val_antes != val_ahora and val_ahora not in ("N/D", "Pendiente"):
                    cambios[campo] = (val_antes, val_ahora)

            if cambios and alertas_activas:
                ok, info = enviar_alerta_telegram(
                    bot_token, chat_id, guia, cambios, datos_nuevos
                )
                st.session_state.historial_alertas.insert(
                    0,
                    {
                        "Hora": datos_nuevos.get("Última Consulta", ""),
                        "Guía": guia,
                        "Cambio Detectado": ", ".join(
                            f"{k}: {v[0]} → {v[1]}" for k, v in cambios.items()
                        ),
                        "Estado Telegram": (
                            f"✅ Enviado (ID {info})"
                            if ok
                            else f"❌ Error: {info[:45]}"
                        ),
                    },
                )

        st.session_state.guias_db[guia] = datos_nuevos
        st.session_state.ultimo_snapshot_guias[guia] = {
            campo: datos_nuevos.get(campo) for campo in CAMPOS_MONITOREADOS
        }


# --- ESTADO INICIAL ---
if "guias_db" not in st.session_state:
    st.session_state.guias_db = {}
if "input_guia" not in st.session_state:
    st.session_state.input_guia = ""
if "historial_alertas" not in st.session_state:
    st.session_state.historial_alertas = []

# --- BARRA LATERAL: CONFIGURACIÓN DE TELEGRAM ---
token_def, chat_id_def = _obtener_credenciales_telegram()

with st.sidebar:
    st.header("📲 Alertas Telegram")
    alertas_tg = st.checkbox("Enviar alerta al detectar cambios", value=True)
    tg_chat_id = st.text_input(
        "Chat ID destino",
        value=chat_id_def,
        placeholder="123456789",
        help="Tu Chat ID personal o el de un grupo (suele empezar con -100...).",
    )
    tg_bot_token = st.text_input(
        "Bot Token",
        value=token_def,
        type="password",
        placeholder="123456:ABC-DEF...",
        help="Token entregado por @BotFather al crear tu bot.",
    )

    if tg_bot_token and tg_chat_id:
        st.caption("Estado: Credenciales cargadas")
    else:
        st.caption("Estado: Pendiente de credenciales")

    if st.button("📨 Enviar alerta de prueba"):
        datos_prueba = {
            "Origen": "MIA",
            "Destino": "LIM",
            "Vuelos": "LA-2481",
            "Última Consulta": _hora_actual_lima(),
        }
        cambios_prueba = {"ETD": ("21-Dec-2026 16:05", "21-Dec-2026 18:30")}
        ok, info = enviar_alerta_telegram(
            tg_bot_token,
            tg_chat_id,
            "045-57294893",
            cambios_prueba,
            datos_prueba,
        )
        st.session_state.historial_alertas.insert(
            0,
            {
                "Hora": datos_prueba["Última Consulta"],
                "Guía": "045-57294893 (PRUEBA)",
                "Cambio Detectado": "ETD: 21-Dec-2026 16:05 → 21-Dec-2026 18:30",
                "Estado Telegram": (
                    f"✅ Enviado (ID {info})"
                    if ok
                    else f"❌ Error: {info[:45]}"
                ),
            },
        )
        if ok:
            st.success("Alerta de prueba enviada a Telegram.")
        else:
            st.error(f"Error al enviar: {info}")

# --- ENCABEZADO Y ESTADO ---
st.title("📦 Sistema de Monitoreo de Carga Aérea - LATAM Cargo")
st.write(
    "Monitoreo rápido en tiempo real directamente desde el portal oficial de LATAM Cargo."
)

# --- FASE 1: INGRESO Y VALIDACIÓN DE GUÍA ---
st.subheader("1. Ingrese Número de Guía")

col1, col2 = st.columns([3, 1])
with col1:
    numero_guia = st.text_input(
        "Número de Guía (Formato XXX-XXXXXXXX):",
        value=st.session_state.input_guia,
        placeholder="XXX-XXXXXXXX",
        key="widget_guia",
    )

with col2:
    st.write(" ")
    st.write(" ")
    boton_agregar = st.button("➕ Agregar a Monitoreo")

patron_guia = r"^\d{3}-\d{8}$"

if boton_agregar:
    guia_limpia = numero_guia.strip()
    if re.match(patron_guia, guia_limpia):
        if guia_limpia not in st.session_state.guias_db:
            st.session_state.guias_db[guia_limpia] = {
                "Estado": "Pendiente",
                "Origen": "Pendiente",
                "Destino": "Pendiente",
                "Vuelos": "Pendiente",
                "ETD": "Pendiente",
                "ETA": "Pendiente",
                "Piezas": "Pendiente",
                "Última Consulta": "Sin consultar",
            }
            st.session_state.input_guia = ""
            st.success(f"Guía {guia_limpia} agregada correctamente.")
            st.rerun()
        else:
            st.warning("Esta guía ya está registrada en la lista.")
    else:
        st.error("❌ Formato incorrecto. Ejemplo válido: 045-56598360")

# --- FUNCIONES DE EXTRACCIÓN ESTABLE ---
AEROPUERTOS = ["MIA", "LIM", "SCL", "UIO", "BOG", "EZE", "JFK", "VVI", "MDE"]
PATRON_FECHA = r"\d{1,2}[\-\/][A-Za-z]{3}[\-\/]\d{4}\s\d{2}:\d{2}"
PATRON_VUELO = r"^[A-Z0-9]{2,3}[\-\s]?\d{3,4}$"


def _resultado_cargado(texto, guia, correlativo):
    tiene_guia = (guia in texto) or (correlativo in texto)
    tiene_aeropuerto = any(re.search(rf"\b{ap}\b", texto) for ap in AEROPUERTOS)
    tiene_fecha = bool(re.search(PATRON_FECHA, texto))
    tiene_estado = any(
        k in texto
        for k in [
            "Entregado",
            "Delivered",
            "En tránsito",
            "Transit",
            "Recibido",
            "Procesado",
        ]
    )
    return (
        tiene_guia and (tiene_aeropuerto or tiene_fecha or tiene_estado)
    ) or (tiene_aeropuerto and tiene_fecha)


def _es_resultado_incompleto(res):
    return (
        res.get("Origen") == "N/D"
        and res.get("Destino") == "N/D"
        and res.get("Vuelos") == "N/D"
        and res.get("ETD") == "N/D"
        and res.get("ETA") == "N/D"
    )


def _intentar_extraccion_en_pagina(page, guia, max_espera_ms=11000):
    prefijo, correlativo = guia.split("-")
    url = "https://www.latamcargo.com/es/trackshipment"
    hora_consulta = _hora_actual_lima()

    resultado = {
        "Estado": "No encontrado",
        "Origen": "N/D",
        "Destino": "N/D",
        "Vuelos": "N/D",
        "ETD": "N/D",
        "ETA": "N/D",
        "Piezas": "N/D",
        "Última Consulta": hora_consulta,
    }

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=25000)
        page.wait_for_timeout(1200)

        inputs = page.locator("input")
        if inputs.count() >= 2:
            inputs.nth(0).fill(prefijo)
            inputs.nth(1).fill(correlativo)

        page.wait_for_timeout(400)

        try:
            page.click('button:has-text("Buscar"), button[type="submit"]', timeout=5000)
        except Exception:
            page.keyboard.press("Enter")

        intervalo_ms = 400
        acumulado_ms = 0
        texto_completo = ""

        while acumulado_ms < max_espera_ms:
            page.wait_for_timeout(intervalo_ms)
            acumulado_ms += intervalo_ms
            texto_completo = page.inner_text("body")
            if acumulado_ms >= 2600 and _resultado_cargado(
                texto_completo, guia, correlativo
            ):
                page.wait_for_timeout(500)
                texto_completo = page.inner_text("body")
                break

        datos_tabla = page.evaluate("""() => {
            const rows = document.querySelectorAll('tr, .row, .table-row');
            const results = [];
            rows.forEach(row => {
                const cols = row.querySelectorAll('td, th, div');
                const texts = Array.from(cols).map(c => c.innerText.trim()).filter(t => t.length > 0);
                if (texts.length >= 3) {
                    results.push(texts);
                }
            });
            return results;
        }""")

        if "Entregado" in texto_completo or "Delivered" in texto_completo:
            resultado["Estado"] = "✅ Entregado"
        elif "En tránsito" in texto_completo or "Transit" in texto_completo:
            resultado["Estado"] = "✈️ En tránsito"
        elif "Recibido" in texto_completo:
            resultado["Estado"] = "📦 Recibido"
        else:
            resultado["Estado"] = "📋 Procesado"

        for fila in datos_tabla:
            for item in fila:
                if item in AEROPUERTOS:
                    if resultado["Origen"] == "N/D":
                        resultado["Origen"] = item
                    elif resultado["Destino"] == "N/D" and item != resultado["Origen"]:
                        resultado["Destino"] = item
                elif re.match(PATRON_VUELO, item, re.IGNORECASE):
                    resultado["Vuelos"] = item.upper()
                elif re.search(PATRON_FECHA, item):
                    if resultado["ETD"] == "N/D":
                        resultado["ETD"] = item
                    elif resultado["ETA"] == "N/D":
                        resultado["ETA"] = item
                elif (
                    item.isdigit()
                    and 0 < int(item) < 10000
                    and resultado["Piezas"] == "N/D"
                ):
                    resultado["Piezas"] = item

        if resultado["ETD"] == "N/D":
            fechas_encontradas = re.findall(PATRON_FECHA, texto_completo)
            if len(fechas_encontradas) >= 1:
                resultado["ETD"] = fechas_encontradas[0]
            if len(fechas_encontradas) >= 2:
                resultado["ETA"] = fechas_encontradas[1]

        return resultado

    except Exception as e:
        resultado["Estado"] = f"Error: {str(e)[:30]}"
        return resultado


def _consultar_en_pagina(page, guia):
    res = _intentar_extraccion_en_pagina(page, guia, max_espera_ms=11000)
    if _es_resultado_incompleto(res):
        page.wait_for_timeout(1200)
        res_reintento = _intentar_extraccion_en_pagina(page, guia, max_espera_ms=13000)
        if not _es_resultado_incompleto(res_reintento):
            return res_reintento
    return res


def consultar_lote_latam(guias):
    resultados = {}
    if not guias:
        return resultados

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--disable-images",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            )
            context = browser.new_context()
            page = context.new_page()

            for g in guias:
                resultados[g] = _consultar_en_pagina(page, g)
                page.wait_for_timeout(600)

            context.close()
            browser.close()
    except Exception as e:
        hora_error = _hora_actual_lima()
        for g in guias:
            if g not in resultados:
                resultados[g] = {
                    "Estado": f"Error: {str(e)[:30]}",
                    "Origen": "N/D",
                    "Destino": "N/D",
                    "Vuelos": "N/D",
                    "ETD": "N/D",
                    "ETA": "N/D",
                    "Piezas": "N/D",
                    "Última Consulta": hora_error,
                }

    return resultados


# --- FASE 2: PANEL DE MONITOREO Y GESTIÓN ---
st.divider()
st.subheader("2. Panel de Control y Actualización Automática")

auto_refresh = st.checkbox(
    "🔄 Activar actualización automática cada 1 minuto", value=False
)

col_btn1, col_btn2 = st.columns([1, 4])
with col_btn1:
    actualizar_ahora = st.button("🔄 Consultar Ahora")

if actualizar_ahora and st.session_state.guias_db:
    with st.spinner("Actualizando datos en tiempo real..."):
        guias_a_consultar = list(st.session_state.guias_db.keys())
        nuevos_datos = consultar_lote_latam(guias_a_consultar)
        procesar_actualizacion_con_alertas(
            nuevos_datos, alertas_tg, tg_bot_token, tg_chat_id
        )
    st.success("¡Datos actualizados!")
    st.rerun()

if st.session_state.guias_db:
    df = pd.DataFrame.from_dict(st.session_state.guias_db, orient="index")
    df.index.name = "Número de Guía (AWB)"
    df_tabla = df.reset_index()

    df_tabla["Piezas"] = df_tabla["Piezas"].apply(
        lambda v: int(str(v).strip()) if str(v).strip().isdigit() else "—"
    )

    orden_columnas = [
        "Número de Guía (AWB)",
        "Estado",
        "Origen",
        "Destino",
        "Vuelos",
        "ETD",
        "ETA",
        "Piezas",
        "Última Consulta",
    ]
    df_tabla = df_tabla[orden_columnas]

    st.dataframe(
        df_tabla,
        use_container_width=True,
        hide_index=True,
        column_order=orden_columnas,
        column_config={
            "Número de Guía (AWB)": st.column_config.TextColumn("Guía AWB"),
            "Estado": st.column_config.TextColumn("Estado"),
            "Origen": st.column_config.TextColumn("Origen"),
            "Destino": st.column_config.TextColumn("Destino"),
            "Vuelos": st.column_config.TextColumn("Vuelo"),
            "ETD": st.column_config.TextColumn("Salida (ETD)"),
            "ETA": st.column_config.TextColumn("Llegada (ETA)"),
            "Piezas": st.column_config.TextColumn("Piezas"),
            "Última Consulta": st.column_config.TextColumn("Última Consulta"),
        },
    )

    # --- DESCARGA EN EXCEL (.xlsx) E IMAGEN PARA WHATSAPP (.png) ---
    df_alertas_excel = (
        pd.DataFrame(st.session_state.historial_alertas)
        if st.session_state.historial_alertas
        else None
    )
    excel_bytes = generar_excel_bytes(df_tabla, df_alertas_excel)
    timestamp_archivo = _timestamp_archivo_lima()

    png_bytes = generar_imagen_tabla_bytes(
        df_tabla,
        f"LATAM Cargo - {_hora_actual_lima()}",
    )

    col_dl1, col_dl2 = st.columns(2)
    with col_dl1:
        st.download_button(
            label="📥 Descargar Excel (.xlsx)",
            data=excel_bytes,
            file_name=f"latam_cargo_{timestamp_archivo}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    with col_dl2:
        st.download_button(
            label="🖼️ Descargar Imagen para WhatsApp (.png)",
            data=png_bytes,
            file_name=f"latam_cargo_{timestamp_archivo}.png",
            mime="image/png",
            use_container_width=True,
        )

    # --- SECCIÓN DE ELIMINACIÓN INDIVIDUAL ---
    st.write("### 🗑️ Gestión de Guías Registradas")
    st.write("Selecciona una guía de la lista para retirarla del monitoreo:")

    guias_lista = list(st.session_state.guias_db.keys())
    guia_a_borrar = st.selectbox("Elegir Guía a Eliminar:", options=guias_lista)

    if st.button("❌ Eliminar Guía Seleccionada"):
        if guia_a_borrar in st.session_state.guias_db:
            del st.session_state.guias_db[guia_a_borrar]
            st.session_state.get("ultimo_snapshot_guias", {}).pop(guia_a_borrar, None)
            st.success(f"La guía {guia_a_borrar} fue eliminada del panel.")
            st.rerun()
else:
    st.info("Agrega guías arriba para comenzar el monitoreo.")

# --- FASE 3: HISTORIAL DE ALERTAS TELEGRAM ---
st.divider()
st.subheader("3. Historial de Alertas Telegram")
if st.session_state.historial_alertas:
    st.dataframe(
        pd.DataFrame(st.session_state.historial_alertas),
        use_container_width=True,
        hide_index=True,
    )
else:
    st.caption("Aún no se han enviado alertas de cambios.")

if auto_refresh and st.session_state.guias_db:
    time.sleep(60)
    guias_a_consultar = list(st.session_state.guias_db.keys())
    nuevos_datos = consultar_lote_latam(guias_a_consultar)
    procesar_actualizacion_con_alertas(
        nuevos_datos, alertas_tg, tg_bot_token, tg_chat_id
    )
    st.rerun()
