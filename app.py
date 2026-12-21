import os
import re
import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from playwright.sync_api import sync_playwright
from twilio.rest import Client

st.set_page_config(page_title="Rastreador LATAM Cargo - Oficial", layout="wide")

# --- INSTALACIÓN AUTOMÁTICA DE PLAYWRIGHT PARA STREAMLIT CLOUD ---
@st.cache_resource
def instalar_playwright():
    try:
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
    except Exception as e:
        print(f"Error instalando navegador: {e}")

instalar_playwright()

# --- CONFIGURACIÓN DE ALERTAS (TWILIO WHATSAPP) ---
CAMPOS_MONITOREADOS = ["Estado", "Origen", "Destino", "Vuelos", "ETD", "ETA", "Piezas"]

def _obtener_credenciales_twilio():
    try:
        secrets = st.secrets
    except Exception:
        secrets = {}
    sid = secrets.get("TWILIO_ACCOUNT_SID", os.getenv("TWILIO_ACCOUNT_SID", ""))
    token = secrets.get("TWILIO_AUTH_TOKEN", os.getenv("TWILIO_AUTH_TOKEN", ""))
    origen = secrets.get(
        "TWILIO_WHATSAPP_FROM",
        os.getenv("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886"),
    )
    return sid, token, origen

def _normalizar_numero_whatsapp(numero: str) -> str:
    limpio = numero.strip().replace(" ", "")
    if not limpio:
        return ""
    if not limpio.startswith("whatsapp:"):
        if not limpio.startswith("+"):
            limpio = f"+{limpio}"
        limpio = f"whatsapp:{limpio}"
    return limpio

def enviar_alerta_whatsapp(
    destino_raw: str,
    guia: str,
    cambios: dict,
    datos_actuales: dict,
    sid: str,
    token: str,
    origen_raw: str,
):
    destino = _normalizar_numero_whatsapp(destino_raw)
    origen = _normalizar_numero_whatsapp(origen_raw)
    if not (sid and token and destino and origen):
        return False, "Faltan credenciales o número destino de WhatsApp."

    lineas_cambios = [
        f"• {campo}: {anterior} → {nuevo}"
        for campo, (anterior, nuevo) in cambios.items()
    ]
    cuerpo = (
        f"📦 *Alerta LATAM Cargo - Guía {guia}*\n"
        f"Se detectaron cambios:\n"
        + "\n".join(lineas_cambios)
        + f"\n\nRuta: {datos_actuales.get('Origen')} → {datos_actuales.get('Destino')}"
        + f"\nVuelo: {datos_actuales.get('Vuelos')} | Hora: {datos_actuales.get('Última Consulta')}"
    )

    try:
        client = Client(sid, token)
        msg = client.messages.create(from_=origen, to=destino, body=cuerpo)
        return True, msg.sid
    except Exception as e:
        return False, str(e)

def procesar_actualizacion_con_alertas(
    nuevos_datos: dict,
    destino_whatsapp: str,
    alertas_activas: bool,
    sid: str,
    token: str,
    origen_whatsapp: str,
):
    if "ultimo_snapshot_guias" not in st.session_state:
        st.session_state.ultimo_snapshot_guias = {}
    if "historial_alertas_wa" not in st.session_state:
        st.session_state.historial_alertas_wa = []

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
                ok, info = enviar_alerta_whatsapp(
                    destino_whatsapp, guia, cambios, datos_nuevos, sid, token, origen_whatsapp
                )
                st.session_state.historial_alertas_wa.insert(0, {
                    "Hora": datos_nuevos.get("Última Consulta", ""),
                    "Guía": guia,
                    "Cambio Detectado": ", ".join(f"{k}: {v[0]} → {v[1]}" for k, v in cambios.items()),
                    "Estado WA": f"✅ Enviado ({info[:10]}...)" if ok else f"❌ Error: {info[:45]}",
                })

        st.session_state.guias_db[guia] = datos_nuevos
        st.session_state.ultimo_snapshot_guias[guia] = {
            campo: datos_nuevos.get(campo) for campo in CAMPOS_MONITOREADOS
        }

# --- BARRA LATERAL: CONFIGURACIÓN DE WHATSAPP ---
sid_def, token_def, origen_def = _obtener_credenciales_twilio()

with st.sidebar:
    st.header("📲 Alertas WhatsApp (Twilio)")
    alertas_wa = st.checkbox("Enviar alerta al detectar cambios", value=True)
    numero_wa = st.text_input(
        "Número destino (con código país)",
        placeholder="+51987654321",
        help="Ej. +51... para Perú. En sandbox de Twilio, el destino debe unirse primero.",
    )
    with st.expander("Credenciales Twilio (opcional)"):
        twilio_sid = st.text_input("Account SID", value=sid_def, type="password")
        twilio_token = st.text_input("Auth Token", value=token_def, type="password")
        twilio_from = st.text_input("WhatsApp From", value=origen_def)

    if twilio_sid and twilio_token:
        st.caption("Estado: Credenciales cargadas")
    else:
        st.caption("Estado: Pendiente de credenciales")

# --- ENCABEZADO Y ESTADO ---
st.title("📦 Sistema de Monitoreo de Carga Aérea - LATAM Cargo")
st.write("Monitoreo rápido en tiempo real directamente desde el portal oficial de LATAM Cargo.")

if "guias_db" not in st.session_state:
    st.session_state.guias_db = {}
if "input_guia" not in st.session_state:
    st.session_state.input_guia = ""
if "historial_alertas_wa" not in st.session_state:
    st.session_state.historial_alertas_wa = []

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

def _hora_actual_lima():
    try:
        zona_horaria = ZoneInfo("America/Lima")
        return datetime.now(zona_horaria).strftime("%H:%M:%S")
    except Exception:
        return datetime.now().strftime("%H:%M:%S")

def _resultado_cargado(texto, guia, correlativo):
    tiene_guia = (guia in texto) or (correlativo in texto)
    tiene_aeropuerto = any(re.search(rf"\b{ap}\b", texto) for ap in AEROPUERTOS)
    tiene_fecha = bool(re.search(PATRON_FECHA, texto))
    tiene_estado = any(
        k in texto
        for k in ["Entregado", "Delivered", "En tránsito", "Transit", "Recibido", "Procesado"]
    )
    return (tiene_guia and (tiene_aeropuerto or tiene_fecha or tiene_estado)) or (
        tiene_aeropuerto and tiene_fecha
    )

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
            if acumulado_ms >= 2600 and _resultado_cargado(texto_completo, guia, correlativo):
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
                elif item.isdigit() and 0 < int(item) < 10000 and resultado["Piezas"] == "N/D":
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

auto_refresh = st.checkbox("🔄 Activar actualización automática cada 1 minuto", value=False)

col_btn1, col_btn2 = st.columns([1, 4])
with col_btn1:
    actualizar_ahora = st.button("🔄 Consultar Ahora")

if actualizar_ahora and st.session_state.guias_db:
    with st.spinner("Actualizando datos en tiempo real..."):
        guias_a_consultar = list(st.session_state.guias_db.keys())
        nuevos_datos = consultar_lote_latam(guias_a_consultar)
        procesar_actualizacion_con_alertas(
            nuevos_datos, numero_wa, alertas_wa, twilio_sid, twilio_token, twilio_from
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

    st.dataframe(
        df_tabla,
        use_container_width=True,
        hide_index=True,
        column_order=[
            "Número de Guía (AWB)",
            "Estado",
            "Origen",
            "Destino",
            "Vuelos",
            "ETD",
            "ETA",
            "Piezas",
            "Última Consulta",
        ],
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

# --- FASE 3: HISTORIAL DE ALERTAS WHATSAPP ---
st.divider()
st.subheader("3. Historial de Alertas WA")
if st.session_state.historial_alertas_wa:
    st.dataframe(
        pd.DataFrame(st.session_state.historial_alertas_wa),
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
        nuevos_datos, numero_wa, alertas_wa, twilio_sid, twilio_token, twilio_from
    )
    st.rerun()
