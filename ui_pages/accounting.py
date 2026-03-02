import streamlit as st
import pandas as pd
import plotly.express as px
import sqlite3
import logging
from pathlib import Path

logger = logging.getLogger(__name__)
DB_PATH = Path(__file__).parent.parent / "wb_cache.db"

def render_accounting_page():
    st.markdown("<div class='main-header'>🧾 Учетная система (P&L)</div>", unsafe_allow_html=True)
    
    if 'user' not in st.session_state or st.session_state.user is None:
        st.warning("⚠️ Пожалуйста, авторизуйтесь для доступа к учетной системе.")
        return
        
    if 'agent' not in st.session_state or st.session_state.agent is None:
        st.warning("⚠️ Агент не инициализирован. Добавьте магазин на главной странице.")
        return

    user_id = st.session_state.user.get('id')
    tab_costs, tab_expenses, tab_summary = st.tabs(["💰 Себестоимость", "📉 Прочие расходы", "📊 Чистая прибыль"])
    
    with tab_costs:
        st.subheader("Настройка себестоимости")
        if st.button("📥 Синхронизировать товары из WB"):
            with st.spinner("Загрузка каталога из WB..."):
                try:
                    products = st.session_state.agent.products.get_all_products(limit=500)
                    if products:
                        with sqlite3.connect(DB_PATH) as conn:
                            for p in products:
                                # Безопасное получение данных из объекта (Pydantic или dict)
                                nm_id = getattr(p, 'nm_id', p.get('nm_id') if isinstance(p, dict) else None)
                                vendor_code = getattr(p, 'vendor_code', p.get('vendor_code') if isinstance(p, dict) else '')
                                if nm_id:
                                    conn.execute(
                                        "INSERT OR IGNORE INTO product_costs (nm_id, vendor_code, user_id) VALUES (?, ?, ?)",
                                        (nm_id, vendor_code, user_id)
                                    )
                        st.success(f"✅ Каталог синхронизирован ({len(products)} товаров)")
                    else:
                        st.info("Каталог пуст.")
                except Exception as e:
                    st.error(f"❌ Ошибка синхронизации: {e}")

        try:
            with sqlite3.connect(DB_PATH) as conn:
                df = pd.read_sql_query("SELECT nm_id, vendor_code, purchase_price, tax_percent FROM product_costs WHERE user_id = ?", conn, params=(user_id,))
        except Exception as e:
            st.error(f"⚠️ Ошибка чтения базы данных: {e}")
            df = pd.DataFrame()

        if not df.empty:
            st.info("💡 Укажите цену закупки и налог для точного расчета прибыли.")
            edited_df = st.data_editor(df, key="costs_editor", hide_index=True, use_container_width=True)
            if st.button("💾 Сохранить изменения"):
                with st.spinner("Сохранение..."):
                    try:
                        with sqlite3.connect(DB_PATH) as conn:
                            for _, row in edited_df.iterrows():
                                conn.execute(
                                    "UPDATE product_costs SET purchase_price = ?, tax_percent = ? WHERE nm_id = ? AND user_id = ?",
                                    (row['purchase_price'], row['tax_percent'], row['nm_id'], user_id)
                                )
                        st.success("✅ Цены закупки сохранены!")
                    except Exception as e:
                        st.error(f"❌ Ошибка сохранения: {e}")

    with tab_expenses:
        st.subheader("Операционные расходы")
        st.write("Добавьте аренду, зарплаты, рекламу и другие расходы за текущий месяц.")
        col1, col2, col3 = st.columns([2, 1, 1])
        cat = col1.text_input("Категория (на что потратили):", placeholder="Напр: Аренда офиса")
        amount = col2.number_input("Сумма (₽):", min_value=0.0, step=100.0)
        if col3.button("➕ Добавить расход"):
            if cat and amount > 0:
                try:
                    with sqlite3.connect(DB_PATH) as conn:
                        conn.execute("INSERT INTO expenses (category, amount, date, user_id) VALUES (?, ?, ?, ?)", 
                                    (cat, amount, pd.Timestamp.now().strftime("%Y-%m-%d"), user_id))
                    st.success("Добавлено")
                    st.rerun()
                except Exception as e:
                    st.error(f"Ошибка БД: {e}")
        
        try:
            with sqlite3.connect(DB_PATH) as conn:
                exp_df = pd.read_sql_query("SELECT id, category, amount, date FROM expenses WHERE user_id = ? ORDER BY date DESC", conn, params=(user_id,))
                if not exp_df.empty:
                    st.markdown("#### История расходов")
                    st.table(exp_df.drop(columns=['id']))
        except Exception as e:
            logger.error(f"Error reading expenses: {e}")

    with tab_summary:
        _render_detailed_pnl(user_id)

def _render_detailed_pnl(user_id):
    st.subheader("📊 Детальный расчет прибыли (P&L)")
    
    col_btn1, col_btn2 = st.columns(2)
    if col_btn1.button("🔄 1. Обновить отчеты из WB"):
        with st.spinner("Загрузка отчетов из Wildberries..."):
            try:
                st.session_state.agent.analytics.load_and_save_reports(user_id)
                st.success("✅ Отчеты синхронизированы!")
                st.rerun()
            except Exception as e:
                st.error(f"Ошибка API: {e}")

    if col_btn2.button("📈 2. Рассчитать прибыль"):
        with st.spinner("Расчет финансовых показателей..."):
            try:
                data = st.session_state.agent.analytics.get_full_pnl_data(user_id)
                st.session_state.pnl_data = data
                st.success("✅ Расчет выполнен!")
            except Exception as e:
                st.error(f"Ошибка расчета: {e}")

    data = st.session_state.get('pnl_data')
    
    if not data or data.get('gross_revenue', 0) == 0:
        st.warning("⚠️ Нет данных для отображения. Пожалуйста, выполните обновление и расчет выше.")
        return

    # Основные метрики
    c1, c2, c3, c4 = st.columns(4)
    gross = data.get('gross_revenue', 0)
    profit = data.get('net_profit', 0)
    cogs = data.get('total_cogs', 0)
    
    c1.metric("💰 Выручка", f"{gross:,.0f} ₽")
    c2.metric("📉 Расходы (всего)", f"-{gross - profit:,.0f} ₽")
    c3.metric("📈 Чистая прибыль", f"{profit:,.0f} ₽")
    roi = (profit / cogs * 100) if cogs > 0 else 0
    c4.metric("📊 ROI", f"{roi:.1f}%")

    st.markdown("---")
    
    # Визуализация структуры
    col_chart, col_table = st.columns([1, 1])
    
    with col_chart:
        # Готовим данные для круговой диаграммы (только положительные значения для px.pie)
        costs_breakdown = {
            'Чистая прибыль': max(0, profit),
            'Себестоимость (COGS)': max(0, cogs),
            'Комиссия WB': max(0, data.get('total_commission', 0)),
            'Логистика WB': max(0, data.get('total_logistics', 0)),
            'Налоги': max(0, data.get('total_taxes', 0)),
            'Хранение/Штрафы': max(0, data.get('total_storage', 0) + data.get('total_penalties', 0)),
            'Прочие расходы': max(0, data.get('other_expenses', 0))
        }
        fig = px.pie(
            names=list(costs_breakdown.keys()), 
            values=list(costs_breakdown.values()),
            title="Структура выручки",
            hole=0.4,
            color_discrete_sequence=px.colors.sequential.RdBu
        )
        st.plotly_chart(fig, use_container_width=True)

    with col_table:
        st.write("**Детализация показателей:**")
        stats_df = pd.DataFrame([
            {"Показатель": "Выручка (Gross)", "Сумма": f"{gross:,.2f} ₽"},
            {"Показатель": "Выплата от WB", "Сумма": f"{data.get('net_payout', 0):,.2f} ₽"},
            {"Показатель": "Логистика", "Сумма": f"-{data.get('total_logistics', 0):,.2f} ₽"},
            {"Показатель": "Себестоимость (COGS)", "Сумма": f"-{cogs:,.2f} ₽"},
            {"Показатель": "Налоги (расчетные)", "Сумма": f"-{data.get('total_taxes', 0):,.2f} ₽"},
            {"Показатель": "Прочие расходы", "Сумма": f"-{data.get('other_expenses', 0):,.2f} ₽"},
            {"Показатель": "ИТОГО ЧИСТАЯ ПРИБЫЛЬ", "Сумма": f"{profit:,.2f} ₽"},
        ])
        st.table(stats_df.set_index("Показатель"))
