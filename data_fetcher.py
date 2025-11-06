import os
from datetime import datetime
import requests
import pandas as pd
import plotly.express as px
from dash import Dash, dcc, html, Input, Output, State, dash_table
from dash.dash_table.Format import Format, Group, Scheme

# --- Endpoints Vélib (temps réel) ---
URL_INFO = "https://velib-metropole-opendata.smovengo.cloud/opendata/Velib_Metropole/station_information.json"
URL_STATUS = "https://velib-metropole-opendata.smovengo.cloud/opendata/Velib_Metropole/station_status.json"

HEADERS = {"User-Agent": "velib_dashboard/1.0 (+dash)"}
TIMEOUT = 10


def get_json(url: str):
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def load_station_info() -> pd.DataFrame:
    info = get_json(URL_INFO).get("data", {}).get("stations", [])
    df = pd.DataFrame(info)
    keep = ["station_id", "name", "lat", "lon", "capacity", "stationCode", "rental_methods"]
    for c in keep:
        if c not in df.columns:
            df[c] = None
    df = df[keep].copy()
    # Ensure coordinates are numeric
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lon"] = pd.to_numeric(df["lon"], errors="coerce")
    df["station_id"] = df["station_id"].astype(str)
    df["capacity"] = pd.to_numeric(df["capacity"], errors="coerce")
    # Normaliser les champs optionnels
    if "rental_methods" not in df.columns:
        df["rental_methods"] = [[] for _ in range(len(df))]
    df["rental_methods"] = df["rental_methods"].apply(lambda x: x if isinstance(x, list) else [])
    # Drapeau : accepte CB (CREDITCARD)
    df["accept_cb"] = df["rental_methods"].apply(lambda lst: any(str(m).upper() == "CREDITCARD" for m in lst))
    # stationCode peut manquer
    if "stationCode" not in df.columns:
        df["stationCode"] = None
    return df



# --- Helper: extract mechanical/ebike counts from multiple GBFS variants ---
def _extract_type_counts(rec: dict):
    """Return (mechanical_count, ebike_count) from a station_status record.
    Supports both `num_bikes_available_types` and `vehicle_types_available` patterns.
    """
    mech = None
    ebi = None

    # Pattern A: num_bikes_available_types (dict or list[dict])
    types = rec.get("num_bikes_available_types")
    if isinstance(types, dict):
        mech = types.get("mechanical")
        ebi = types.get("ebike")
    elif isinstance(types, list):
        for d in types:
            if isinstance(d, dict):
                if mech is None and "mechanical" in d:
                    mech = d.get("mechanical")
                if ebi is None and "ebike" in d:
                    ebi = d.get("ebike")

    # Pattern B: vehicle_types_available [{vehicle_type_id, count}, ...]
    if (mech is None and ebi is None) or (mech in (None, 0) and ebi in (None, 0)):
        vta = rec.get("vehicle_types_available", [])
        if isinstance(vta, list):
            mech2 = 0
            ebi2 = 0
            found_any = False
            for ent in vta:
                if not isinstance(ent, dict):
                    continue
                vtid = str(ent.get("vehicle_type_id", "")).lower()
                cnt = ent.get("count", 0) or 0
                try:
                    cnt = int(cnt)
                except Exception:
                    cnt = 0
                # Heuristics: map id to mechanical vs electric
                if any(k in vtid for k in ["elect", "e-bike", "ebike", "electric_assist", "e_", "e-bike"]):
                    ebi2 += max(cnt, 0)
                    found_any = True
                else:
                    mech2 += max(cnt, 0)
                    found_any = True
            if found_any:
                if mech is None:
                    mech = mech2
                if ebi is None:
                    ebi = ebi2

    # Final sanitization
    try:
        mech = int(mech) if mech is not None else 0
    except Exception:
        mech = 0
    try:
        ebi = int(ebi) if ebi is not None else 0
    except Exception:
        ebi = 0
    return mech, ebi


def load_status() -> pd.DataFrame:
    status = get_json(URL_STATUS).get("data", {}).get("stations", [])
    rows = []
    for rec in status:
        mech_cnt, ebi_cnt = _extract_type_counts(rec)
        rows.append({
            "station_id": str(rec.get("station_id")),
            "is_installed": rec.get("is_installed"),
            "is_renting": rec.get("is_renting"),
            "is_returning": rec.get("is_returning"),
            "last_reported": rec.get("last_reported"),
            "num_bikes_available": rec.get("num_bikes_available", rec.get("numBikesAvailable")),
            "num_docks_available": rec.get("num_docks_available", rec.get("numDocksAvailable")),
            "mechanical_available": mech_cnt,
            "ebike_available": ebi_cnt,
        })
    df = pd.DataFrame(rows)
    for c in ["num_bikes_available", "num_docks_available", "mechanical_available", "ebike_available"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
        else:
            df[c] = 0
    # normaliser is_renting -> bool
    if "is_renting" in df.columns:
        df["is_renting"] = df["is_renting"].astype(str).str.lower().isin(["1", "true", "yes"])
    else:
        df["is_renting"] = True
    return df


def make_live_df(station_info: pd.DataFrame) -> pd.DataFrame:
    st = load_status()
    # Use left join to keep all stations even if status is missing
    df = station_info.merge(st, on="station_id", how="left")
    # Ensure numeric and fill missing values
    for c in ["num_bikes_available", "num_docks_available", "mechanical_available", "ebike_available"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    df["capacity"] = pd.to_numeric(df["capacity"], errors="coerce").fillna(0)
    # Compute taux_dispo safely
    df["taux_dispo"] = (df["num_bikes_available"] / df["capacity"].replace(0, pd.NA) * 100).fillna(0).round(2)
    df["taux_dispo"] = df["taux_dispo"].clip(lower=0, upper=100)
    # Add local timestamp and readable status
    df["last_updated_local"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    df["status_label"] = df["is_renting"].map({True: "Ouverte", False: "Fermée"}).fillna("Inconnue")
    # Drop invalid coordinates
    df = df.dropna(subset=["lat", "lon"])
    df = df[(df["lat"] != 0) & (df["lon"] != 0)]
    return df


# Charger les métadonnées au démarrage
STATION_INFO = load_station_info()

# Bornes de capacité pour le slider
CAP_MIN = int(pd.to_numeric(STATION_INFO["capacity"], errors="coerce").fillna(0).min()) if not STATION_INFO.empty else 0
CAP_MAX = int(pd.to_numeric(STATION_INFO["capacity"], errors="coerce").fillna(0).max()) if not STATION_INFO.empty else 50
if CAP_MAX < 10:
    CAP_MAX = 10

app = Dash(__name__)
app.title = "Vélib • Temps réel"

app.layout = html.Div(
    style={
        "fontFamily": "system-ui, -apple-system, Segoe UI, Roboto",
        "padding": "12px 18px",
        "backgroundColor": "#f7f8fa"
    },
    children=[
        html.H2(
            "Vélib’ – Dispo temps réel (Dash)",
            style={
                "margin": "4px 0 14px",
                "fontWeight": 800,
                "letterSpacing": "0.2px",
                "fontSize": "28px",
                "color": "#111827"
            }
        ),
        html.Div(id="kpis", style={"display": "flex", "gap": "16px", "flexWrap": "wrap", "marginBottom": "12px"}),
        html.Div(style={
            "display": "flex",
            "gap": "12px",
            "flexWrap": "wrap",
            "alignItems": "center",
            "marginBottom": "14px",
            "background": "#ffffff",
            "border": "1px solid #eef0f3",
            "borderRadius": "12px",
            "boxShadow": "0 2px 8px rgba(0,0,0,0.06)",
            "padding": "10px 12px",
            "position": "sticky",
            "top": "8px",
            "zIndex": 5
        }, children=[
            dcc.Input(id="q", placeholder="Rechercher une station…", type="text", style={"minWidth": "260px"}),
            html.Div([
                html.Label("Vélos min/station", style={"fontSize": "12px", "opacity": 0.7}),
                dcc.Input(id="min_bikes", type="number", min=0, max=100, step=1, value=0,
                          style={"width": "120px"}),
            ], style={"display": "flex", "flexDirection": "column"}),
            dcc.Dropdown(
                id="renting",
                options=[
                    {"label": "Toutes", "value": "all"},
                    {"label": "En location (ouverte)", "value": "open"},
                    {"label": "Hors location (fermée)", "value": "closed"},
                ],
                value="all",
                clearable=False,
                style={"width": "260px"}
            ),
            dcc.RadioItems(
                id="bike_type",
                options=[
                    {"label": "Tous vélos", "value": "all"},
                    {"label": "Mécaniques", "value": "mechanical"},
                    {"label": "Électriques", "value": "ebike"},
                ],
                value="all",
                inline=True,
                style={"marginLeft": "8px"}
            ),
            html.Div([
                html.Label("Capacité min", style={"fontSize": "12px", "opacity": 0.7}),
                dcc.Input(id="min_capacity", type="number", min=CAP_MIN, max=CAP_MAX, step=1, value=CAP_MIN,
                          style={"width": "120px"}),
            ], style={"display": "flex", "flexDirection": "column"}),
            dcc.Dropdown(
                id="cb_filter",
                options=[
                    {"label": "CB : toutes", "value": "all"},
                    {"label": "CB acceptée", "value": "cb"},
                    {"label": "Sans CB", "value": "nocb"},
                ],
                value="all",
                clearable=False,
                style={"width": "200px"}
            ),
            html.Div([
                html.Label("Taux min (%)", style={"fontSize": "12px", "opacity": 0.7}),
                dcc.Input(id="min_taux", type="number", min=0, max=100, step=5, value=0,
                          style={"width": "120px"}),
            ], style={"display": "flex", "flexDirection": "column"}),
            dcc.Checklist(id="pause", options=[{"label": "Pause auto-refresh", "value": "pause"}],
                          value=[], inline=True, style={"marginLeft": "8px"}),
            dcc.Dropdown(
                id="refresh_interval",
                options=[
                    {"label": "⏱️ 5 sec", "value": 5},
                    {"label": "15 sec", "value": 15},
                    {"label": "30 sec", "value": 30},
                    {"label": "60 sec", "value": 60},
                ],
                value=5,
                clearable=False,
                style={"width": "140px", "marginLeft": "8px"},
            ),
            html.Button(
                "Réinitialiser filtres",
                id="reset_filters",
                n_clicks=0,
                style={
                    "padding": "8px 12px",
                    "border": "1px solid #e5e7eb",
                    "borderRadius": "8px",
                    "background": "#ffffff",
                    "boxShadow": "0 1px 4px rgba(0,0,0,0.04)"
                }
            ),
            dcc.RadioItems(
                id="view_mode",
                options=[
                    {"label": "Points", "value": "points"},
                    {"label": "Chaleur", "value": "heat"},
                ],
                value="points",
                inline=True,
                style={"marginLeft": "8px"}
            ),
            dcc.Checklist(
                id="dark",
                options=[{"label": "Mode sombre", "value": "dark"}],
                value=[], inline=True,
                style={"marginLeft": "8px"}
            ),
        ]),
        dcc.Graph(id="map", style={"height": "72vh"}),
        dcc.Graph(id="types", style={"height": "36vh"}),
        html.Div(
            style={
                "display": "grid",
                "gridTemplateColumns": "1fr 1fr",
                "gap": "12px",
                "marginTop": "12px",
            },
            children=[
                html.Div([
                    html.H4("Top 10 — Stations avec le plus de vélos disponibles", style={"margin": "0 0 6px", "color": "#111827"}),
                    dash_table.DataTable(
                        id="top_bikes_table",
                        data=[], columns=[],
                        sort_action="native",
                        page_action="none",
                        style_table={"height": "360px", "overflowY": "auto", "border": "1px solid #e5e7eb", "borderRadius": "12px"},
                        style_header={"backgroundColor": "#f3f4f6", "fontWeight": "700", "border": "1px solid #e5e7eb", "textAlign": "left"},
                        style_cell={"padding": "10px", "border": "1px solid #f1f5f9", "fontSize": "13px", "backgroundColor": "white"},
                        style_cell_conditional=[
                            {"if": {"column_id": "name"}, "textAlign": "left", "maxWidth": "320px", "whiteSpace": "normal"},
                            {"if": {"column_id": "num_bikes_available"}, "textAlign": "right"},
                            {"if": {"column_id": "mechanical_available"}, "textAlign": "right"},
                            {"if": {"column_id": "ebike_available"}, "textAlign": "right"},
                            {"if": {"column_id": "num_docks_available"}, "textAlign": "right"},
                            {"if": {"column_id": "capacity"}, "textAlign": "right"},
                            {"if": {"column_id": "taux_dispo"}, "textAlign": "right"},
                        ],
                        style_data_conditional=[
                            {"if": {"row_index": "odd"}, "backgroundColor": "#fafafa"},
                        ],
                    ),
                ], style={"background": "#ffffff", "padding": "10px", "border": "1px solid #eef0f3", "borderRadius": "12px", "boxShadow": "0 2px 8px rgba(0,0,0,0.06)"}),
                html.Div([
                    html.H4("Top 10 — Stations avec le plus de bornes libres", style={"margin": "0 0 6px", "color": "#111827"}),
                    dash_table.DataTable(
                        id="top_docks_table",
                        data=[], columns=[],
                        sort_action="native",
                        page_action="none",
                        style_table={"height": "360px", "overflowY": "auto", "border": "1px solid #e5e7eb", "borderRadius": "12px"},
                        style_header={"backgroundColor": "#f3f4f6", "fontWeight": "700", "border": "1px solid #e5e7eb", "textAlign": "left"},
                        style_cell={"padding": "10px", "border": "1px solid #f1f5f9", "fontSize": "13px", "backgroundColor": "white"},
                        style_cell_conditional=[
                            {"if": {"column_id": "name"}, "textAlign": "left", "maxWidth": "320px", "whiteSpace": "normal"},
                            {"if": {"column_id": "num_bikes_available"}, "textAlign": "right"},
                            {"if": {"column_id": "mechanical_available"}, "textAlign": "right"},
                            {"if": {"column_id": "ebike_available"}, "textAlign": "right"},
                            {"if": {"column_id": "num_docks_available"}, "textAlign": "right"},
                            {"if": {"column_id": "capacity"}, "textAlign": "right"},
                            {"if": {"column_id": "taux_dispo"}, "textAlign": "right"},
                        ],
                        style_data_conditional=[
                            {"if": {"row_index": "odd"}, "backgroundColor": "#fafafa"},
                        ],
                    ),
                ], style={"background": "#ffffff", "padding": "10px", "border": "1px solid #eef0f3", "borderRadius": "12px", "boxShadow": "0 2px 8px rgba(0,0,0,0.06)"}),
                html.Div([
                    html.H4("Top 10 — Stations vides (0 vélo)", style={"margin": "0 0 6px", "color": "#111827"}),
                    dash_table.DataTable(
                        id="top_empty_table",
                        data=[], columns=[],
                        sort_action="native",
                        page_action="none",
                        style_table={"height": "300px", "overflowY": "auto", "border": "1px solid #e5e7eb", "borderRadius": "12px"},
                        style_header={"backgroundColor": "#f3f4f6", "fontWeight": "700", "border": "1px solid #e5e7eb", "textAlign": "left"},
                        style_cell={"padding": "10px", "border": "1px solid #f1f5f9", "fontSize": "13px", "backgroundColor": "white"},
                    ),
                ], style={"background": "#ffffff", "padding": "10px", "border": "1px solid #eef0f3", "borderRadius": "12px", "boxShadow": "0 2px 8px rgba(0,0,0,0.06)"}),
                html.Div([
                    html.H4("Top 10 — Stations pleines (0 borne libre)", style={"margin": "0 0 6px", "color": "#111827"}),
                    dash_table.DataTable(
                        id="top_full_table",
                        data=[], columns=[],
                        sort_action="native",
                        page_action="none",
                        style_table={"height": "300px", "overflowY": "auto", "border": "1px solid #e5e7eb", "borderRadius": "12px"},
                        style_header={"backgroundColor": "#f3f4f6", "fontWeight": "700", "border": "1px solid #e5e7eb", "textAlign": "left"},
                        style_cell={"padding": "10px", "border": "1px solid #f1f5f9", "fontSize": "13px", "backgroundColor": "white"},
                    ),
                ], style={"background": "#ffffff", "padding": "10px", "border": "1px solid #eef0f3", "borderRadius": "12px", "boxShadow": "0 2px 8px rgba(0,0,0,0.06)"}),
            ]
        ),
        html.Div(id="updated_at", style={"opacity": 0.7, "fontSize": "12px", "marginTop": "6px"}),
        dcc.Store(id="live_df"),
        html.Button("Exporter CSV (filtré)", id="dl_btn", n_clicks=0),
        dcc.Download(id="dl_csv"),
        dcc.Interval(id="refresh", interval=5 * 1000, n_intervals=0),  # default 5s
    ]
)

# Callback to update refresh interval dynamically
@app.callback(Output("refresh", "interval"), Input("refresh_interval", "value"))
def update_refresh_interval(value):
    # Met à jour la fréquence de rafraîchissement en ms
    try:
        return int(value) * 1000
    except Exception:
        return 5000


def filter_df(df: pd.DataFrame, q: str, min_bikes: int, renting: str, bike_type: str, min_capacity: int, cb_filter: str, min_taux: int) -> pd.DataFrame:
    dff = df.copy()
    if q:
        ql = q.lower()
        dff = dff[dff["name"].str.lower().str.contains(ql, na=False)]
    if renting == "open":
        dff = dff[dff["is_renting"] == True]
    elif renting == "closed":
        dff = dff[dff["is_renting"] == False]
    if bike_type == "mechanical":
        dff = dff[dff["mechanical_available"] > 0]
    elif bike_type == "ebike":
        dff = dff[dff["ebike_available"] > 0]
    if min_bikes and min_bikes > 0:
        dff = dff[dff["num_bikes_available"] >= min_bikes]
    # capacité minimale
    if min_capacity is not None:
        dff = dff[pd.to_numeric(dff["capacity"], errors="coerce").fillna(0) >= int(min_capacity)]
    # filtre CB
    if cb_filter == "cb":
        if "accept_cb" in dff.columns:
            dff = dff[dff["accept_cb"] == True]
    elif cb_filter == "nocb":
        if "accept_cb" in dff.columns:
            dff = dff[(dff["accept_cb"] == False) | (dff["accept_cb"].isna())]
    # filtre sur taux de dispo minimum
    if "taux_dispo" in dff.columns and min_taux is not None:
        dff = dff[dff["taux_dispo"].fillna(0) >= float(min_taux)]
    return dff


@app.callback(
    [Output("live_df", "data"), Output("updated_at", "children")],
    Input("refresh", "n_intervals"),
    prevent_initial_call=False,
)
def refresh_data(n):
    try:
        df = make_live_df(STATION_INFO)
        meta = f"Dernière mise à jour : {df['last_updated_local'].iloc[0]} • {len(df)} stations totales"
        return df.to_dict("records"), meta
    except Exception as e:
        return [], f"Erreur API : {e}"


@app.callback(
    [Output("map", "figure"),
     Output("kpis", "children"),
     Output("types", "figure"),
     Output("top_bikes_table", "data"),
     Output("top_bikes_table", "columns"),
     Output("top_docks_table", "data"),
     Output("top_docks_table", "columns"),
     Output("top_empty_table", "data"),
     Output("top_empty_table", "columns"),
     Output("top_full_table", "data"),
     Output("top_full_table", "columns")],
    [Input("live_df", "data"),
     Input("q", "value"),
     Input("min_bikes", "value"),
     Input("renting", "value"),
     Input("bike_type", "value"),
     Input("min_capacity", "value"),
     Input("cb_filter", "value"),
     Input("min_taux", "value"),
     Input("dark", "value"),
     Input("view_mode", "value")]
)
def update_dashboard(data, q, min_bikes, renting, bike_type, min_capacity, cb_filter, min_taux, dark, view_mode):
    df = pd.DataFrame(data or [])
    if df.empty:
        empty_fig = px.scatter_mapbox(pd.DataFrame(columns=["lat", "lon"]), lat="lat", lon="lon", zoom=11, height=600)
        empty_fig.update_layout(mapbox=dict(style="carto-positron", center={"lat": 48.8566, "lon": 2.3522}, zoom=11), margin=dict(l=0, r=0, t=0, b=0), template="plotly_white", uirevision="keep")
        empty_bar = px.bar(pd.DataFrame({"Type": [], "Vélos dispo": []}), x="Type", y="Vélos dispo")
        return (empty_fig,
                [html.Div("Aucune donnée", style={"padding": "8px 12px", "border": "1px solid #ddd"})],
                empty_bar,
                [], [], [], [], [], [], [], [])

    try:
        # Appliquer les filtres puis assainir les coordonnées
        dff = filter_df(df, q, min_bikes or 0, renting, bike_type, min_capacity or 0, cb_filter or "all", min_taux or 0)
        if "lat" in dff.columns:
            dff["lat"] = pd.to_numeric(dff["lat"], errors="coerce")
        if "lon" in dff.columns:
            dff["lon"] = pd.to_numeric(dff["lon"], errors="coerce")
        dff = dff.dropna(subset=["lat", "lon"])  # drop rows with invalid coords

        # Theme vars for dark mode
        is_dark = "dark" in (dark or [])
        tpl = "plotly_dark" if is_dark else "plotly_white"
        map_style = "carto-darkmatter" if is_dark else "carto-positron"
        font_color = "#e5e7eb" if is_dark else "#111827"
        panel_bg = "#111827" if is_dark else "#ffffff"

        # Centre de la carte (Paris par défaut)
        center = {
            "lat": float(dff["lat"].mean()) if not dff.empty else 48.8566,
            "lon": float(dff["lon"].mean()) if not dff.empty else 2.3522,
        }

        # KPIs
        total_bikes = int(dff["num_bikes_available"].sum()) if not dff.empty else 0
        mech = int(dff.get("mechanical_available", pd.Series(dtype=int)).sum())
        ebi = int(dff.get("ebike_available", pd.Series(dtype=int)).sum())
        taux = round(dff.get("taux_dispo", pd.Series(dtype=float)).dropna().mean(), 1) if not dff.empty else 0.0

        kpi_style = {
            "padding": "14px 18px",
            "background": panel_bg,
            "border": "1px solid #eef0f3",
            "borderRadius": "12px",
            "boxShadow": "0 2px 8px rgba(0,0,0,0.06)",
            "minWidth": "180px",
            "color": font_color
        }
        kpis = [
            html.Div([html.Div("Vélos dispo", style={"fontSize": "12px", "opacity": 0.7}), html.Div(f"{total_bikes:,}".replace(",", " "), style={"fontWeight": 700, "fontSize": "22px"})], style=kpi_style),
            html.Div([html.Div("Mécaniques", style={"fontSize": "12px", "opacity": 0.7}), html.Div(f"{mech:,}".replace(",", " "), style={"fontWeight": 700, "fontSize": "22px"})], style=kpi_style),
            html.Div([html.Div("Électriques", style={"fontSize": "12px", "opacity": 0.7}), html.Div(f"{ebi:,}".replace(",", " "), style={"fontWeight": 700, "fontSize": "22px"})], style=kpi_style),
            html.Div([html.Div("Bornes libres", style={"fontSize": "12px", "opacity": 0.7}), html.Div(f"{int(dff['num_docks_available'].sum()):,}".replace(",", " "), style={"fontWeight": 700, "fontSize": "22px"})], style=kpi_style),
            html.Div([html.Div("Taux moyen (%)", style={"fontSize": "12px", "opacity": 0.7}), html.Div(f"{taux} %", style={"fontWeight": 700, "fontSize": "22px"})], style=kpi_style),
        ]

        # Catégories de taux (pour couleurs discrètes lisibles)
        dff["taux_dispo"] = pd.to_numeric(dff.get("taux_dispo", 0), errors="coerce").fillna(0).clip(0, 100)
        bins = [0, 10, 30, 60, 80, 100.1]
        labels = ["0–10 %", "10–30 %", "30–60 %", "60–80 %", "80–100 %"]
        try:
            dff["taux_cat"] = pd.cut(
                dff["taux_dispo"],
                bins=bins,
                labels=labels,
                include_lowest=True,
                right=True,
            ).astype(str)
        except Exception:
            dff["taux_cat"] = "30–60 %"
        # Sécuriser les NaN éventuels pour éviter la couleur par défaut "bleu"
        dff["taux_cat"] = dff["taux_cat"].replace({"nan": "30–60 %"})
        color_map = {
            "0–10 %": "#dc2626",     # rouge
            "10–30 %": "#f59e0b",    # orange
            "30–60 %": "#facc15",    # jaune
            "60–80 %": "#84cc16",    # vert lime
            "80–100 %": "#22c55e",   # vert
        }

        # Map figure
        if dff.empty:
            fig_map = px.scatter_mapbox(pd.DataFrame(columns=["lat", "lon"]), lat="lat", lon="lon", zoom=11, height=600)
            fig_map.update_layout(mapbox=dict(style=map_style, center=center, zoom=11), margin=dict(l=0, r=0, t=0, b=0), template=tpl, uirevision="keep")
        else:
            if (view_mode or "points") == "heat":
                # Vue chaleur (heatmap) basée sur le nombre de vélos disponibles
                fig_map = px.density_mapbox(
                    dff,
                    lat="lat", lon="lon",
                    z="num_bikes_available",
                    radius=18,
                    center=center,
                    zoom=11,
                    height=600,
                    color_continuous_scale="Turbo",
                )
                fig_map.update_layout(
                    mapbox_style=map_style,
                    template=tpl,
                    margin=dict(l=0, r=0, t=0, b=0),
                    coloraxis_colorbar=dict(title="Intensité (vélos)", thickness=12, bgcolor="rgba(255,255,255,0.6)" if not is_dark else "rgba(0,0,0,0.4)"),
                    uirevision="keep",
                )
            else:
                # Vue points (par défaut) avec palette discrète (pas de bleu ciel)
                fig_map = px.scatter_mapbox(
                    dff,
                    lat="lat", lon="lon",
                    color="taux_cat",
                    color_discrete_map=color_map,
                    size="num_bikes_available",
                    size_max=22,
                    hover_name="name",
                    custom_data=[
                        "capacity", "stationCode", "accept_cb",
                        "num_bikes_available", "mechanical_available", "ebike_available",
                        "num_docks_available", "taux_dispo"
                    ],
                    zoom=11, height=600
                )
                fig_map.update_traces(marker=dict(opacity=0.9, sizemin=6))
                fig_map.update_traces(hovertemplate=(
                    "<b>%{hovertext}</b><br>"
                    "Capacité : %{customdata[0]}<br>"
                    "Code : %{customdata[1]} | CB : %{customdata[2]}<br>"
                    "Vélos : %{customdata[3]} (M : %{customdata[4]} • E : %{customdata[5]})<br>"
                    "Bornes libres : %{customdata[6]}<br>"
                    "Taux : %{customdata[7]}%<extra></extra>"
                ))
                fig_map.update_layout(
                    mapbox_style=map_style,
                    template=tpl,
                    margin=dict(l=0, r=0, t=0, b=0),
                    legend_title_text="Taux de disponibilité",
                    legend=dict(bgcolor="rgba(255,255,255,0.6)" if not is_dark else "rgba(0,0,0,0.4)", orientation="h", yanchor="bottom", y=0.01, x=0.02),
                    uirevision="keep",
                )
            # Appliquer le centre dynamique dans tous les cas
            fig_map.update_layout(mapbox=dict(center=center, zoom=11))

        # Types figure
        if not dff.empty and {"mechanical_available", "ebike_available"}.issubset(dff.columns):
            mech_sum = int(dff["mechanical_available"].sum())
            ebi_sum = int(dff["ebike_available"].sum())
            tot_sum = max(mech_sum + ebi_sum, 1)
            agg = pd.DataFrame({
                "Type": ["Mécaniques", "Électriques"],
                "Vélos dispo": [mech_sum, ebi_sum],
                "Texte": [f"{mech_sum:,}\n{mech_sum/tot_sum:.0%}".replace(",", " "), f"{ebi_sum:,}\n{ebi_sum/tot_sum:.0%}".replace(",", " ")]
            })
            fig_types = px.bar(
                agg, x="Type", y="Vélos dispo", text="Texte", color="Type",
                color_discrete_map={"Mécaniques": "#3498db", "Électriques": "#9b59b6"},
            )
            fig_types.update_traces(texttemplate="%{text}", textposition="outside", opacity=0.95)
            fig_types.update_layout(
                title="🚲 Répartition des vélos disponibles par type",
                title_font_size=18, title_x=0.02,
                xaxis_title="", yaxis_title="Vélos disponibles",
                template=tpl,
                plot_bgcolor=panel_bg, paper_bgcolor=panel_bg,
                font=dict(color=font_color, family="Inter, Segoe UI, system-ui"),
                showlegend=False, margin=dict(l=20, r=20, t=50, b=20), height=420, bargap=0.4
            )
            fig_types.update_yaxes(showgrid=True, gridwidth=0.5, gridcolor="#eef0f3")
        else:
            fig_types = px.bar(pd.DataFrame({"Type": [], "Vélos dispo": []}), x="Type", y="Vélos dispo")
            fig_types.update_layout(title="🚲 Répartition des vélos disponibles par type",
                                    plot_bgcolor="#f9f9f9", paper_bgcolor="#f9f9f9",
                                    margin=dict(l=20, r=20, t=50, b=20), height=420)

        # Top 10 tables (on filtered set)
        base_cols = ["name", "num_bikes_available", "mechanical_available", "ebike_available", "num_docks_available", "capacity", "taux_dispo"]
        tb = dff[base_cols].copy()
        tb["taux_dispo"] = tb["taux_dispo"].round(1)
        top_bikes = tb.sort_values("num_bikes_available", ascending=False).head(10)
        top_docks = tb.sort_values("num_docks_available", ascending=False).head(10)
        # New: Top 10 empty and full stations
        top_empty = tb[tb["num_bikes_available"] == 0].sort_values(["capacity", "num_docks_available"], ascending=[False, False]).head(10)
        top_full = tb[tb["num_docks_available"] == 0].sort_values(["capacity", "num_bikes_available"], ascending=[False, False]).head(10)
        top_empty = top_empty[["name", "num_bikes_available", "mechanical_available", "ebike_available", "num_docks_available", "capacity", "taux_dispo"]]
        top_full = top_full[["name", "num_bikes_available", "mechanical_available", "ebike_available", "num_docks_available", "capacity", "taux_dispo"]]
        # Build DataTable-compatible structures (French labels + formats)
        from dash.dash_table.Format import Format, Scheme, Group
        fmt_int = Format(precision=0, scheme=Scheme.fixed, group=Group.yes, group_delimiter=" ", decimal_delimiter=",")
        fmt_pct = Format(precision=1, scheme=Scheme.fixed, decimal_delimiter=",")
        cols_bikes = [
            {"name": "Station", "id": "name", "type": "text"},
            {"name": "Vélos dispo", "id": "num_bikes_available", "type": "numeric", "format": fmt_int},
            {"name": "Mécaniques", "id": "mechanical_available", "type": "numeric", "format": fmt_int},
            {"name": "Électriques", "id": "ebike_available", "type": "numeric", "format": fmt_int},
            {"name": "Bornes libres", "id": "num_docks_available", "type": "numeric", "format": fmt_int},
            {"name": "Capacité", "id": "capacity", "type": "numeric", "format": fmt_int},
            {"name": "Taux dispo (%)", "id": "taux_dispo", "type": "numeric", "format": fmt_pct},
        ]
        cols_docks = [
            {"name": "Station", "id": "name", "type": "text"},
            {"name": "Vélos dispo", "id": "num_bikes_available", "type": "numeric", "format": fmt_int},
            {"name": "Mécaniques", "id": "mechanical_available", "type": "numeric", "format": fmt_int},
            {"name": "Électriques", "id": "ebike_available", "type": "numeric", "format": fmt_int},
            {"name": "Bornes libres", "id": "num_docks_available", "type": "numeric", "format": fmt_int},
            {"name": "Capacité", "id": "capacity", "type": "numeric", "format": fmt_int},
            {"name": "Taux dispo (%)", "id": "taux_dispo", "type": "numeric", "format": fmt_pct},
        ]
        cols_empty = cols_bikes
        cols_full = cols_bikes
        data_bikes = top_bikes.to_dict("records")
        data_docks = top_docks.to_dict("records")
        data_empty = top_empty.to_dict("records")
        data_full = top_full.to_dict("records")
        return fig_map, kpis, fig_types, data_bikes, cols_bikes, data_docks, cols_docks, data_empty, cols_empty, data_full, cols_full

    except Exception as e:
        # Fallback ultra-robuste en cas d'exception pour éviter l'écran blanc
        safe_map = px.scatter_mapbox(pd.DataFrame(columns=["lat", "lon"]), lat="lat", lon="lon", zoom=11, height=600)
        safe_map.update_layout(mapbox_style="open-street-map", margin=dict(l=0, r=0, t=0, b=0), uirevision="keep")
        kpi_msg = [html.Div(f"Erreur UI: {e}", style={"padding": "8px 12px", "border": "1px solid #f59e0b", "background": "#fff7ed"})]
        safe_types = px.bar(pd.DataFrame({"Type": [], "Vélos dispo": []}), x="Type", y="Vélos dispo")
        safe_types.update_layout(plot_bgcolor="#f9f9f9", paper_bgcolor="#f9f9f9", margin=dict(l=20, r=20, t=20, b=20), height=420)
        return safe_map, kpi_msg, safe_types, [], [], [], [], [], [], [], []




@app.callback(Output("refresh", "disabled"), Input("pause", "value"))
def toggle_pause(values):
    return "pause" in (values or [])


# Callback to reset all filters to defaults
@app.callback(
    [Output("q", "value"),
     Output("min_bikes", "value"),
     Output("renting", "value"),
     Output("bike_type", "value"),
     Output("min_capacity", "value"),
     Output("cb_filter", "value"),
     Output("min_taux", "value"),
     Output("refresh_interval", "value"),
     Output("pause", "value")],
    Input("reset_filters", "n_clicks"),
    prevent_initial_call=True,
)
def reset_filters(n):
    return "", 0, "all", "all", CAP_MIN, "all", 0, 5, []


@app.callback(
    Output("dl_csv", "data"),
    Input("dl_btn", "n_clicks"),
    State("live_df", "data"),
    State("q", "value"),
    State("min_bikes", "value"),
    State("renting", "value"),
    State("bike_type", "value"),
    State("min_capacity", "value"),
    State("cb_filter", "value"),
    State("min_taux", "value"),
    prevent_initial_call=True,
)
def download_csv(n_clicks, data, q, min_bikes, renting, bike_type, min_capacity, cb_filter, min_taux):
    df = pd.DataFrame(data or [])
    if df.empty:
        return None
    dff = filter_df(df, q, min_bikes or 0, renting, bike_type, min_capacity or 0, cb_filter or "all", min_taux or 0)
    return dcc.send_data_frame(dff.to_csv, "velib_filtre.csv", index=False)


if __name__ == "__main__":
    import webbrowser
    import socket
    import os

    # Trouver un port libre (commence à 8050)
    port = 8050
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    while sock.connect_ex(("127.0.0.1", port)) == 0:
        port += 1
    sock.close()

    url = f"http://127.0.0.1:{port}/"
    print(f"🚀 Dashboard en cours de lancement sur {url}")

    # N'ouvrir le navigateur qu'une seule fois (évite les doubles onglets en mode debug)
    if os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        try:
            webbrowser.open_new(url)
        except Exception:
            print("⚠️ Impossible d'ouvrir le navigateur automatiquement.")

    app.run(debug=True, port=port)