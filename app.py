"""
Dashboard Analitik Kepuasan & Sentimen Ulasan Amazon (AmazonRvw)
Tugas 2 - Analisis Big Data

Alur: Parquet hasil olahan offline -> DuckDB (filter + agregasi) -> Polars -> Plotly -> Streamlit.
Dashboard HANYA membaca Parquet; NLP (sentimen) sudah dikerjakan offline.

Kolom yang diharapkan di Parquet (ubah konstanta di bawah jika berbeda):
  kategori, tanggal (DATE), rating, sentimen, verified_purchase (BOOL),
  panjang_ulasan, helpful_vote
"""
import datetime
import glob
import os

import duckdb
import plotly.express as px
import plotly.graph_objects as go
import polars as pl
import streamlit as st

# ------------------------------------------------------------------ Konfigurasi
DATA_GLOB = os.getenv("DATA_GLOB", "data/*.parquet")
SENT_COLORS = {
    "positif": "#2E9E5B", "positive": "#2E9E5B",
    "netral": "#9CA3AF", "neutral": "#9CA3AF",
    "negatif": "#D64545", "negative": "#D64545",
}
PRIMARY, DARK = "#FF9900", "#232F3E"

st.set_page_config(page_title="AmazonRvw Dashboard", page_icon="🛒", layout="wide")


# ------------------------------------------------------------------ Data layer
@st.cache_resource
def get_con():
    """Satu koneksi DuckDB untuk seluruh sesi. Jika Parquet belum ada -> data demo."""
    con = duckdb.connect()
    if glob.glob(DATA_GLOB):
        con.execute(f"CREATE VIEW reviews AS SELECT * FROM read_parquet('{DATA_GLOB}')")
        return con, False
    con.execute("""
        CREATE TABLE reviews AS
        SELECT
            (['All_Beauty','Handmade_Products','Appliances'])[1 + CAST(hash(i) % 3 AS INTEGER)] AS kategori,
            DATE '2012-01-01' + CAST(hash(i * 7) % 4000 AS INTEGER) AS tanggal,
            1 + CAST(hash(i * 3) % 5 AS INTEGER) AS rating,
            CASE WHEN hash(i * 3) % 5 >= 3 THEN 'positif'
                 WHEN hash(i * 3) % 5 = 2 THEN 'netral' ELSE 'negatif' END AS sentimen,
            hash(i * 11) % 10 < 7 AS verified_purchase,
            CAST(20 + hash(i * 13) % 400 AS INTEGER) AS panjang_ulasan,
            CAST(hash(i * 17) % 15 AS INTEGER) AS helpful_vote
        FROM range(200000) t(i)
    """)
    return con, True


@st.cache_data(show_spinner=False)
def run(sql: str, params: tuple = ()) -> pl.DataFrame:
    """Jalankan SQL di DuckDB dan kembalikan Polars DataFrame (di-cache)."""
    con, _ = get_con()
    res = con.cursor().execute(sql, list(params))
    if hasattr(res, "pl"):  # DuckDB 1.x
        return res.pl()
    if hasattr(res, "to_arrow_table"):  # DuckDB 2.x
        return pl.from_arrow(res.to_arrow_table())
    return pl.from_arrow(res.fetch_arrow_table())


def build_where(cats, d1, d2, sents, ver):
    cond = [
        "tanggal BETWEEN ? AND ?",
        f"kategori IN ({','.join(['?'] * len(cats))})",
        f"sentimen IN ({','.join(['?'] * len(sents))})",
    ]
    params = [d1, d2, *cats, *sents]
    if ver == "Verified saja":
        cond.append("verified_purchase")
    elif ver == "Non-verified saja":
        cond.append("NOT verified_purchase")
    return "WHERE " + " AND ".join(cond), tuple(params)


def flag_outlier_iqr(df: pl.DataFrame, col: str, k: float = 1.5) -> pl.DataFrame:
    q1, q3 = df[col].quantile(0.25), df[col].quantile(0.75)
    iqr = q3 - q1
    return df.with_columns(((pl.col(col) < q1 - k * iqr) | (pl.col(col) > q3 + k * iqr)).alias("is_outlier"))


def show(fig, container=st):
    """Tampilkan grafik lebar penuh (kompatibel Streamlit lama dan baru)."""
    try:
        container.plotly_chart(fig, width="stretch")
    except TypeError:
        container.plotly_chart(fig, use_container_width=True)


def show_df(df):
    try:
        st.dataframe(df, width="stretch")
    except TypeError:
        st.dataframe(df, use_container_width=True)


# ------------------------------------------------------------------ Header & sidebar
_, is_demo = get_con()
st.title("🛒 Dashboard Kepuasan & Sentimen Ulasan Amazon")
st.caption("Amazon Reviews 2023 · All_Beauty, Handmade_Products, Appliances · NLP diproses offline, dashboard membaca Parquet")
if is_demo:
    st.warning("File Parquet belum ditemukan di `data/`. Menampilkan DATA DEMO.")

st.sidebar.header("🔍 Filter")
all_cats = run("SELECT DISTINCT kategori FROM reviews ORDER BY 1")["kategori"].to_list()
all_sents = run("SELECT DISTINCT sentimen FROM reviews ORDER BY 1")["sentimen"].to_list()
rng = run("SELECT MIN(tanggal) AS a, MAX(tanggal) AS b FROM reviews").row(0)

cats = st.sidebar.multiselect("Kategori produk", all_cats, default=all_cats)
yr = st.sidebar.slider("Rentang tahun", rng[0].year, rng[1].year, (rng[0].year, rng[1].year))
dr = (datetime.date(yr[0], 1, 1), datetime.date(yr[1], 12, 31))
sents = st.sidebar.multiselect("Sentimen", all_sents, default=all_sents)
ver = st.sidebar.radio("Status pembelian", ["Semua", "Verified saja", "Non-verified saja"])

if not cats or not sents:
    st.info("Pilih minimal satu kategori dan satu sentimen di sidebar.")
    st.stop()

where, params = build_where(cats, dr[0], dr[1], sents, ver)

# ------------------------------------------------------------------ KPI
kpi = run(f"""
    SELECT COUNT(*) AS n, AVG(rating) AS r,
           AVG(CASE WHEN verified_purchase THEN 1.0 ELSE 0.0 END) AS v,
           COALESCE(SUM(helpful_vote), 0) AS h
    FROM reviews {where}
""", params).row(0)

if not kpi[0]:
    st.warning("Tidak ada data untuk kombinasi filter ini.")
    st.stop()

k1, k2, k3, k4 = st.columns(4)
k1.metric("Total ulasan", f"{kpi[0]:,}")
k2.metric("Rata-rata rating", f"{kpi[1]:.2f} ⭐")
k3.metric("Pembeli asli (verified)", f"{kpi[2] * 100:.1f}%")
k4.metric("Total klik bermanfaat", f"{int(kpi[3]):,}")

tab1, tab2, tab3, tab4 = st.tabs(["📈 Tren Temporal", "🔎 Distribusi & Anomali", "😊 Perbandingan Kategori & Sentimen", "📋 Tabel Data"])

# Data bulanan dipakai di beberapa tab
monthly = run(f"""
    SELECT date_trunc('month', tanggal)::DATE AS bulan, COUNT(*) AS jumlah, ROUND(AVG(rating), 2) AS rata_rating
    FROM reviews {where} GROUP BY 1 ORDER BY 1
""", params)

# ------------------------------------------------------------------ Tab 1
with tab1:
    st.subheader("Tren ulasan per bulan")
    c_a, c_b = st.columns([1, 3])
    metrik = c_a.radio("Metrik", ["Jumlah ulasan", "Rata-rata rating"])
    win = c_a.slider("Jendela moving average (bulan)", 2, 12, 6)
    col = "jumlah" if metrik == "Jumlah ulasan" else "rata_rating"
    m = monthly.with_columns(pl.col(col).rolling_mean(window_size=win).alias("ma")).to_pandas()

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=m["bulan"], y=m[col], name=metrik, mode="lines", line=dict(color="#FFD699", width=1.5)))
    fig.add_trace(go.Scatter(x=m["bulan"], y=m["ma"], name=f"MA {win} bulan", mode="lines", line=dict(color=PRIMARY, width=3)))
    fig.update_layout(template="plotly_white", hovermode="x unified", xaxis=dict(rangeslider=dict(visible=True)), margin=dict(t=20))
    show(fig, c_b)

    st.subheader("Jumlah ulasan per tahun menurut kategori")
    yearly = run(f"SELECT year(tanggal) AS tahun, kategori, COUNT(*) AS jumlah FROM reviews {where} GROUP BY 1, 2 ORDER BY 1", params).to_pandas()
    show(px.bar(yearly, x="tahun", y="jumlah", color="kategori", template="plotly_white"), st)

# ------------------------------------------------------------------ Tab 2
with tab3:
    l, r = st.columns(2)
    with l:
        st.subheader("Komposisi sentimen per kategori")
        sc = run(f"SELECT kategori, sentimen, COUNT(*) AS jumlah FROM reviews {where} GROUP BY 1, 2", params).to_pandas()
        f = px.bar(sc, x="kategori", y="jumlah", color="sentimen", barmode="stack",
                   color_discrete_map=SENT_COLORS, template="plotly_white")
        f.update_layout(barnorm="percent")
        f.update_yaxes(title="persen (%)")
        show(f, st)
    with r:
        st.subheader("Rata-rata rating per kategori")
        ar = run(f"SELECT kategori, ROUND(AVG(rating), 2) AS rata_rating FROM reviews {where} GROUP BY 1 ORDER BY 2 DESC", params).to_pandas()
        show(px.bar(ar, x="kategori", y="rata_rating", template="plotly_white", color_discrete_sequence=[PRIMARY]), st)

    st.subheader("Verified purchase vs bukan: rata-rata rating")
    vp = (
        run(f"SELECT verified_purchase, kategori, ROUND(AVG(rating), 2) AS rata_rating FROM reviews {where} GROUP BY 1, 2", params)
        .with_columns(pl.when(pl.col("verified_purchase")).then(pl.lit("Verified")).otherwise(pl.lit("Non-verified")).alias("status"))
        .to_pandas()
    )
    show(px.bar(vp, x="kategori", y="rata_rating", color="status", barmode="group", template="plotly_white",
                           color_discrete_map={"Verified": DARK, "Non-verified": PRIMARY}), st)

# ------------------------------------------------------------------ Tab 3
with tab2:
    st.subheader("Deteksi lonjakan ulasan (metode IQR pada jumlah ulasan bulanan)")
    mo = flag_outlier_iqr(monthly, "jumlah").to_pandas()
    out = mo[mo["is_outlier"]]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=mo["bulan"], y=mo["jumlah"], mode="lines", name="Jumlah ulasan", line=dict(color=DARK)))
    fig.add_trace(go.Scatter(x=out["bulan"], y=out["jumlah"], mode="markers", name="Pencilan",
                             marker=dict(color="#D64545", size=10, symbol="diamond")))
    fig.update_layout(template="plotly_white", hovermode="x unified", margin=dict(t=20))
    show(fig, st)
    st.caption(f"{len(out)} bulan terdeteksi sebagai pencilan dari {len(mo)} bulan.")

    st.subheader("Sebaran nilai rating")
    rd = run(f"SELECT rating, COUNT(*) AS jumlah FROM reviews {where} GROUP BY 1 ORDER BY 1", params).to_pandas()
    show(px.bar(rd, x="rating", y="jumlah", template="plotly_white", color_discrete_sequence=[PRIMARY]), st)

    st.subheader("Sebaran panjang ulasan per kategori (sampel 20.000 baris)")
    bx = run(f"SELECT kategori, panjang_ulasan FROM reviews {where} USING SAMPLE 20000 ROWS", params).to_pandas()
    show(px.box(bx, x="kategori", y="panjang_ulasan", color="kategori", template="plotly_white"), st)

# ------------------------------------------------------------------ Tab 4
with tab4:
    st.subheader("Cuplikan data terfilter (500 baris)")
    sample = run(f"""
        SELECT kategori, tanggal, rating, sentimen, verified_purchase, helpful_vote, panjang_ulasan
        FROM reviews {where} LIMIT 500
    """, params)
    show_df(sample.to_pandas())
    st.download_button("⬇️ Download ringkasan bulanan (CSV)", monthly.write_csv(), "ringkasan_bulanan.csv", "text/csv")
