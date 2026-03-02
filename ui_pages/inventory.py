import streamlit as st
import pandas as pd
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

def render_inventory_page():
    """Отрисовка страницы остатков"""
    st.markdown("<div class='main-header'>📋 Остатки товаров</div>", unsafe_allow_html=True)
    
    if 'agent' not in st.session_state or st.session_state.agent is None:
        st.warning("⚠️ Пожалуйста, добавьте магазин для работы с остатками.")
        return

    tab_fbs, tab_fbo, tab_summary = st.tabs(["📦 FBS (Склад продавца)", "🏢 FBO (Склад WB)", "📊 Сводка"])
    
    with tab_fbs:
        if st.button("🔄 Загрузить склады FBS", type="primary"):
            with st.spinner("Загрузка складов..."):
                try:
                    warehouses = st.session_state.agent.inventory.get_warehouses()
                    st.session_state.fbs_warehouses = warehouses if warehouses else []
                    if not st.session_state.fbs_warehouses:
                        st.info("Склады FBS не найдены.")
                except Exception as e:
                    st.error(f"❌ Ошибка загрузки складов: {str(e)}")
        
        if 'fbs_warehouses' in st.session_state and st.session_state.fbs_warehouses:
            warehouse_options = {w.get('name', f"Склад {w.get('id')}"): w.get('id') for w in st.session_state.fbs_warehouses}
            selected_warehouse = st.selectbox("Выберите склад:", options=list(warehouse_options.keys()))
            
            if st.button("📥 Загрузить остатки FBS"):
                with st.spinner("Загрузка остатков..."):
                    try:
                        stocks = st.session_state.agent.inventory.get_stocks(warehouse_options[selected_warehouse])
                        st.session_state.fbs_stocks = stocks if stocks else []
                        if not st.session_state.fbs_stocks:
                            st.info("На выбранном складе нет остатков.")
                    except Exception as e:
                        st.error(f"❌ Ошибка загрузки остатков FBS: {str(e)}")

            if 'fbs_stocks' in st.session_state and st.session_state.fbs_stocks:
                # Добавляем прогноз для FBS
                df = pd.DataFrame(st.session_state.fbs_stocks)
                if not df.empty and 'nmId' in df.columns:
                    with st.spinner("Расчет прогноза..."):
                        try:
                            nm_ids = df['nmId'].unique().tolist()
                            speeds = st.session_state.agent.analytics.get_avg_orders_by_nm_ids(nm_ids)
                            df['Скорость (зак/день)'] = df['nmId'].map(speeds).fillna(0)
                            df['Хватит на (дней)'] = df.apply(
                                lambda x: round(x['amount'] / x['Скорость (зак/день)'], 1) if x['Скорость (зак/день)'] > 0 else "∞", 
                                axis=1
                            )
                        except: pass
                st.dataframe(df, use_container_width=True)
    
    with tab_fbo:
        if st.button("📦 Загрузить остатки FBO", type="primary"):
            with st.spinner("Загрузка данных FBO..."):
                try:
                    stocks = st.session_state.agent.inventory.get_fbo_stocks()
                    st.session_state.fbo_stocks = stocks if stocks else []
                except Exception as e:
                    st.error(f"❌ Ошибка: {str(e)}")
        
        if 'fbo_stocks' in st.session_state and st.session_state.fbo_stocks:
            df = pd.DataFrame(st.session_state.fbo_stocks)
            if not df.empty and 'nmId' in df.columns:
                with st.spinner("Расчет прогноза..."):
                    try:
                        nm_ids = df['nmId'].unique().tolist()
                        speeds = st.session_state.agent.analytics.get_avg_orders_by_nm_ids(nm_ids)
                        df['Заказов/день'] = df['nmId'].map(speeds).fillna(0)
                        df['Хватит на (дней)'] = df.apply(
                            lambda x: round(x['quantity'] / x['Заказов/день'], 1) if x['Заказов/день'] > 0 else "∞", 
                            axis=1
                        )
                        # Переименуем для красоты
                        df = df.rename(columns={'quantity': 'Доступно', 'warehouseName': 'Склад', 'supplierArticle': 'Артикул'})
                    except: pass
            st.dataframe(df, use_container_width=True)

    with tab_summary:
        if st.button("📊 Собрать сводную таблицу", type="primary"):
            st.info("🔄 Сборка сводной таблицы...")
            # Здесь можно добавить логику объединения FBS и FBO
