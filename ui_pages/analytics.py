import streamlit as st
import pandas as pd
import plotly.express as px
import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

def render_analytics_page():
    """Отрисовка страницы аналитики"""
    st.markdown("<div class='main-header'>📊 Аналитика продаж</div>", unsafe_allow_html=True)
    
    # Создаем вкладки для разных типов аналитики
    tab_analytics, tab_margin, tab_turnover = st.tabs(["📈 Общая аналитика", "💰 Маржинальность", "📦 Оборачиваемость & ABC"])
    
    # Вкладка 1: Общая аналитика
    with tab_analytics:
        col1, col2, col3 = st.columns([2, 2, 1])
        
        with col1:
            period = st.selectbox("Период:", ["7 дней", "30 дней", "90 дней"], key="analytics_period")
            days = {"7 дней": 7, "30 дней": 30, "90 дней": 90}[period]
        
        with col2:
            detail_level = st.selectbox("Детализация:", ["Простая", "Детальная (с вычетами)"], key="analytics_detail")
        
        with col3:
            if st.button("🔄 Обновить", type="primary", key="analytics_refresh"):
                _fetch_analytics_data(days, detail_level)

        if st.session_state.get('revenue_data') is not None:
            _render_revenue_metrics(st.session_state.revenue_data)

        if 'top_products' in st.session_state and st.session_state.top_products:
            st.markdown("### 🔥 Топ товары")
            df = pd.DataFrame(st.session_state.top_products)
            fig = px.bar(df.head(10), x='name', y='revenue', title='Топ 10 товаров по выручке')
            st.plotly_chart(fig, use_container_width=True)
    
    # Вкладка 2: Маржинальность
    with tab_margin:
        _render_margin_tab()

    # Вкладка 3: Оборачиваемость & ABC
    with tab_turnover:
        _render_turnover_abc_tab()

def _render_turnover_abc_tab():
    """Отрисовка вкладки оборачиваемости и ABC анализа"""
    st.markdown("### 📊 Оборачиваемость и ABC-анализ (30 дней)")
    
    if 'agent' not in st.session_state or st.session_state.agent is None:
        st.warning("⚠️ Агент не инициализирован.")
        return

    if st.button("🔍 Запустить глубокий анализ склада", type="primary"):
        with st.spinner("Анализируем продажи и остатки..."):
            try:
                # 1. Получаем контексты от PricingEngine (там уже есть и продажи и остатки)
                from pricing_strategy import PricingEngine
                engine = PricingEngine(
                    products_mgr=st.session_state.agent.products,
                    analytics_mgr=st.session_state.agent.analytics,
                    inventory_mgr=st.session_state.agent.inventory,
                    strategies=[]
                )
                contexts = engine._build_contexts()
                
                if not contexts:
                    st.info("Нет данных для анализа.")
                    return

                # 2. Формируем DataFrame
                data = []
                total_rev = sum(c.revenue_30d for c in contexts)
                
                # Сортируем по выручке для ABC
                contexts.sort(key=lambda x: x.revenue_30d, reverse=True)
                
                running_rev_pct = 0
                for c in contexts:
                    rev_pct = (c.revenue_30d / total_rev * 100) if total_rev > 0 else 0
                    running_rev_pct += rev_pct
                    
                    # Категория ABC
                    if running_rev_pct <= 80: abc = "A (Лидер)"
                    elif running_rev_pct <= 95: abc = "B (Средний)"
                    else: abc = "C (Неликвид)"
                    
                    # Статус остатков
                    stock_status = "OK"
                    if c.days_of_stock < 7: stock_status = "🚨 Дефицит"
                    elif c.days_of_stock > 60: stock_status = "😴 Затоваривание"
                    
                    data.append({
                        "ABC": abc,
                        "Артикул": c.vendor_code,
                        "Товар": c.title[:40],
                        "Выручка (30д)": round(c.revenue_30d, 0),
                        "Продаж/день": round(c.avg_daily_orders, 2),
                        "Остаток": c.stock_total,
                        "Хватит на (дн)": c.days_of_stock,
                        "Статус": stock_status
                    })
                
                st.session_state.turnover_df = pd.DataFrame(data)
                st.success("✅ Анализ завершен!")
            except Exception as e:
                st.error(f"Ошибка анализа: {e}")

    if 'turnover_df' in st.session_state:
        df = st.session_state.turnover_df
        
        # --- СЕКЦИЯ ПЛАНИРОВАНИЯ ЗАКУПОК ---
        st.markdown("---")
        st.subheader("🎯 План закупки для Группы A")
        target_days = st.slider("Целевой запас (дней):", 14, 90, 30)
        
        # Оставляем только группу А для расчета закупки
        df_a = df[df['ABC'].str.contains("A")].copy()
        
        # Подтягиваем себестоимость для расчета бюджета
        cost_prices = {}
        try:
            import sqlite3
            from pathlib import Path
            db_path = Path(__file__).parent.parent / "wb_cache.db"
            with sqlite3.connect(db_path) as conn:
                cursor = conn.execute("SELECT nm_id, purchase_price FROM product_costs WHERE user_id = ?", 
                                   (st.session_state.user.get('id'),))
                cost_prices = {row[0]: row[1] for row in cursor.fetchall()}
        except: pass

        def calc_buy(row):
            # Сколько нужно иметь всего
            needed_total = row['Продаж/день'] * target_days
            # Сколько нужно докупить
            to_buy = max(0, int(needed_total - row['Остаток']))
            # Бюджет (ищем nm_id через артикул в исходных данных или передаем nm_id в df)
            return to_buy

        # Для точности нам нужны nm_id, добавим их в расчет в основном блоке выше (исправлю в след. шаге)
        # А пока считаем штуки
        df_a['Нужно закупить (шт)'] = df_a.apply(lambda x: max(0, int(x['Продаж/день'] * target_days - x['Остаток'])), axis=1)
        
        total_units = df_a['Нужно закупить (шт)'].sum()
        
        col_inv1, col_inv2 = st.columns(2)
        col_inv1.metric("Всего единиц к закупке", f"{total_units:,} шт.")
        col_inv2.info(f"💡 Расчет основан на поддержании запаса на {target_days} дней для товаров, приносящих 80% выручки.")

        if total_units > 0:
            st.dataframe(df_a[df_a['Нужно закупить (шт)'] > 0][['Артикул', 'Товар', 'Продаж/день', 'Остаток', 'Нужно закупить (шт)']], use_container_width=True)
        else:
            st.success("🎉 Запасов группы A достаточно для выбранного периода!")
        
        st.markdown("---")
        # --- КОНЕЦ СЕКЦИИ ПЛАНИРОВАНИЯ ---

        # Краткая сводка
        c1, c2, c3 = st.columns(3)
        c1.metric("Товаров группы A", len(df[df['ABC'].str.contains("A")]))
        c2.metric("Средняя оборачиваемость", f"{df[df['Хватит на (дн)'] != float('inf')]['Хватит на (дн)'].mean():.1f} дн.")
        c3.metric("Товаров в дефиците", len(df[df['Статус'] == "🚨 Дефицит"]))
        
        # Таблица с фильтром по ABC
        abc_filter = st.multiselect("Фильтр по группам:", ["A (Лидер)", "B (Средний)", "C (Неликвид)"], default=["A (Лидер)", "B (Средний)", "C (Неликвид)"])
        filtered_df = df[df['ABC'].isin(abc_filter)]
        
        st.dataframe(
            filtered_df.style.apply(lambda x: ['background-color: #ffcccc' if v == "🚨 Дефицит" else '' for v in x], axis=1),
            use_container_width=True
        )

def _fetch_analytics_data(days, detail_level):
    """Загрузка данных аналитики"""
    if 'agent' not in st.session_state or st.session_state.agent is None:
        st.error("❌ Ошибка: Агент не инициализирован. Добавьте магазин.")
        return

    with st.spinner("Загрузка аналитики..."):
        try:
            if detail_level == "Детальная (с вычетами)":
                revenue = st.session_state.agent.analytics.calculate_revenue_detailed(days=days)
            else:
                revenue = st.session_state.agent.analytics.calculate_revenue(days=days)
            st.session_state.revenue_data = revenue
            
            top = st.session_state.agent.analytics.get_top_products(days=days, limit=20)
            st.session_state.top_products = top
            
            st.success("Данные обновлены!")
        except Exception as e:
            st.error(f"❌ Ошибка: {str(e)}")

def _render_revenue_metrics(rev):
    """Отрисовка метрик выручки"""
    if not isinstance(rev, dict):
        return
        
    if 'net_revenue' in rev:
        st.markdown("### 💰 Финансовый отчет")
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Валовая выручка", f"{rev.get('total_revenue', 0):,.0f} ₽")
        col2.metric("Чистая к выплате", f"{rev.get('net_revenue', 0):,.0f} ₽")
        col3.metric("Комиссия WB", f"{rev.get('total_commission', 0):,.0f} ₽")
        col4.metric("Процент возвратов", f"{rev.get('return_rate', 0):.1f}%")
    else:
        col1, col2, col3 = st.columns(3)
        col1.metric("Выручка", f"{rev.get('total_revenue', 0):,.0f} ₽")
        col2.metric("Продаж", rev.get('total_sales', 0))
        col3.metric("Средний чек", f"{rev.get('average_check', 0):,.0f} ₽")

def _render_margin_tab():
    """Отрисовка вкладки маржинальности"""
    st.markdown("### 💰 Маржинальность по товарам")
    
    if 'agent' not in st.session_state or st.session_state.agent is None:
        st.warning("⚠️ Пожалуйста, добавьте магазин для работы с аналитикой.")
        return

    # Секция управления отчетами
    st.markdown("#### 📥 Загрузка отчетов из Wildberries")
    try:
        db_stats = st.session_state.agent.analytics.get_db_stats()
        if db_stats and db_stats.get('total_records') is not None:
            col1, col2, col3 = st.columns(3)
            col1.metric("Записей в базе", f"{db_stats.get('total_records', 0):,}")
            col2.metric("Уникальных товаров", db_stats.get('unique_products', 0))
            col3.metric("Период данных", f"{db_stats.get('date_from')} - {db_stats.get('date_to')}" if db_stats.get('date_from') else "Нет данных")
    except Exception as e:
        logger.error(f"Error rendering margin tab stats: {e}")

    if st.button("📥 Загрузить новые отчеты", type="primary"):
        with st.spinner("Загрузка отчетов из WB..."):
            try:
                user_id = st.session_state.user.get('id') if st.session_state.get('user') else None
                if not user_id:
                    st.error("Пользователь не авторизован")
                    return
                result = st.session_state.agent.analytics.load_and_save_reports(
                    user_id, days=90
                )
                st.success(f"✅ Загружено {result['loaded']} записей")
                st.rerun()
            except Exception as e:
                st.error(f"Ошибка: {e}")

    # Расчет маржи
    st.markdown("---")
    if st.button("📊 Рассчитать маржинальность", key="calc_margin_btn"):
        with st.spinner("Расчет..."):
            user = st.session_state.get('user')
            if not user or 'id' not in user:
                st.error("Пользователь не авторизован")
                return
            user_id = user['id']
            margin_data = st.session_state.agent.analytics.get_margin_by_product(user_id, days=30)
            st.session_state.margin_data = margin_data
            if margin_data:
                st.success(f"Расчет выполнен для {len(margin_data)} товаров")
    
    if 'margin_data' in st.session_state and st.session_state.margin_data:
        df = pd.DataFrame(st.session_state.margin_data)
        st.dataframe(df, use_container_width=True)
