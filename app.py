"""網頁畫面。執行：streamlit run app.py"""
import sqlite3
from datetime import date

import streamlit as st

import inventory as inv

st.set_page_config(page_title="倉儲庫存系統")
db = inv.connect()
inv.seed(db)

st.title("簡易倉儲庫存系統")
page = st.sidebar.radio("功能", ["庫存總覽", "入庫／出庫", "盤點調整", "進出貨報表", "新增產品"])
if "msg" in st.session_state:
    st.success(st.session_state.pop("msg"))

products = inv.stock_list(db)
label = {p["id"]: f"{p['sku']} {p['name']}（現有 {p['qty']}）" for p in products}


def done(message):
    st.session_state["msg"] = message
    st.rerun()


def table(rows, names):
    st.dataframe([{names[k]: r[k] for k in names} for r in rows], hide_index=True, width="stretch")


if page == "庫存總覽":
    for p in inv.low_stock(db):
        st.warning(f"低庫存：{p['sku']} {p['name']} 剩 {p['qty']}，安全庫存 {p['safety_stock']}")
    table(products, {"sku": "料號", "name": "品名", "qty": "現有庫存", "safety_stock": "安全庫存"})
    pid = st.selectbox("查看某項產品的紀錄", list(label), format_func=label.get)
    table(inv.history(db, pid), {"created_at": "時間", "kind": "類型", "change": "增減", "reason": "備註"})

elif page == "入庫／出庫":
    with st.form("move"):
        pid = st.selectbox("產品", list(label), format_func=label.get)
        kind = st.radio("類型", ["入庫", "出庫"], horizontal=True)
        qty = st.number_input("數量", min_value=1, step=1)
        reason = st.text_input("備註")
        if st.form_submit_button("送出"):
            try:
                (inv.stock_in if kind == "入庫" else inv.stock_out)(db, pid, int(qty), reason)
                done(f"{kind}完成")
            except ValueError as e:
                st.error(str(e))

elif page == "盤點調整":
    with st.form("adjust"):
        pid = st.selectbox("產品", list(label), format_func=label.get)
        counted = st.number_input("實際盤點數量", min_value=0, step=1)
        reason = st.text_input("調整原因（必填）")
        if st.form_submit_button("確認調整"):
            try:
                inv.adjust(db, pid, int(counted), reason)
                done("盤點調整完成")
            except ValueError as e:
                st.error(str(e))

elif page == "進出貨報表":
    start = st.date_input("開始日期", date.today().replace(day=1))
    end = st.date_input("結束日期", date.today())
    rows = inv.report(db, start.isoformat(), end.isoformat())
    if not rows:
        st.info("這段期間沒有進出紀錄")
        st.stop()
    table(rows, {"sku": "料號", "name": "品名", "total_in": "入庫", "total_out": "出庫", "total_adjust": "盤點增減"})
    st.bar_chart([{"料號": r["sku"], "入庫": r["total_in"], "出庫": r["total_out"]} for r in rows],
                 x="料號", y=["入庫", "出庫"], stack=False)
    st.download_button("下載報表 (CSV)", inv.report_csv(rows).encode("utf-8-sig"),
                       f"report_{start}_{end}.csv", "text/csv")

else:
    with st.form("new"):
        sku = st.text_input("料號")
        name = st.text_input("品名")
        safety = st.number_input("安全庫存", min_value=0, step=1)
        if st.form_submit_button("新增"):
            try:
                inv.add_product(db, sku, name, int(safety))
                done("已新增產品")
            except sqlite3.IntegrityError:
                st.error("這個料號已經存在")
            except ValueError as e:
                st.error(str(e))
