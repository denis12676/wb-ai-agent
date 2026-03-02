import streamlit as st
import pandas as pd
import plotly.express as px
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

def render_home_page():
    """Отрисовка главной страницы дашборда"""
    
    # Modern header with top bar
    col_title, col_period = st.columns([3, 1])
    with col_title:
        st.markdown("<div class='main-header'>📊 Сводка по финансам</div>", unsafe_allow_html=True)
    with col_period:
        period = st.selectbox("Период:", ["7 дней", "30 дней", "90 дней"], index=1, key="home_period_select")
    
    if 'agent' not in st.session_state or st.session_state.agent is None:
        st.warning("⚠️ Агент не инициализирован. Пожалуйста, добавьте магазин для загрузки данных.")
        st.info("💡 Вы можете сделать это в боковом меню или на главной вкладке 'Настройки'.")
        return

    # Top navigation tabs
    tab_ozon, tab_wb = st.tabs(["🟣 Wildberries", "🔵 Ozon"])
    
    with tab_wb:
        # Quick stats in modern card layout
        col1, col2, col3, col4 = st.columns(4)
        
        try:
            days = {"7 дней": 7, "30 дней": 30, "90 дней": 90}[period]
            revenue = st.session_state.agent.analytics.calculate_revenue(days=days)
            if not revenue:
                revenue = {}
            
            with col1:
                st.markdown(f"""
                <div class='metric-card'>
                    <div class='metric-label'>Выручка</div>
                    <div class='metric-value'>{revenue.get('total_revenue', 0):,.0f} ₽</div>
                </div>
                """, unsafe_allow_html=True)
            
            with col2:
                st.markdown(f"""
                <div class='metric-card'>
                    <div class='metric-label'>Продаж</div>
                    <div class='metric-value'>{revenue.get('total_sales', 0)}</div>
                </div>
                """, unsafe_allow_html=True)
            
            with col3:
                st.markdown(f"""
                <div class='metric-card'>
                    <div class='metric-label'>Средний чек</div>
                    <div class='metric-value'>{revenue.get('average_check', 0):,.0f} ₽</div>
                </div>
                """, unsafe_allow_html=True)
            
            with col4:
                # Get products count safely
                try:
                    products = st.session_state.agent.products.get_all_products(limit=1)
                    count_text = f"{len(products) if products else 0}+"
                except:
                    count_text = "..."
                st.markdown(f"""
                <div class='metric-card'>
                    <div class='metric-label'>Товаров</div>
                    <div class='metric-value'>{count_text}</div>
                </div>
                """, unsafe_allow_html=True)
                
        except Exception as e:
            st.error(f"❌ Ошибка загрузки метрик: {str(e)}")
        
        # Section with charts
        st.markdown("---")
        st.markdown("### 📈 Аналитика продаж")
        
        col_chart, col_info = st.columns([2, 1])
        
        with col_chart:
            try:
                # Get top products for chart
                top = st.session_state.agent.analytics.get_top_products(days=30, limit=10)
                if top:
                    df = pd.DataFrame(top)
                    fig = px.bar(
                        df, 
                        x='name', 
                        y='revenue', 
                        title='Топ товаров по выручке (30 дней)',
                        template='plotly_dark',
                        color_discrete_sequence=['#8b5cf6']
                    )
                    fig.update_layout(
                        plot_bgcolor='rgba(0,0,0,0)',
                        paper_bgcolor='rgba(0,0,0,0)',
                        font_color='#f1f5f9'
                    )
                    st.plotly_chart(fig, use_container_width=True)
                else:
                    st.info("ℹ️ Нет данных о продажных трендах за этот период.")
            except Exception as e:
                logger.error(f"Home chart error: {e}")
                st.warning("⚠️ Не удалось построить график.")
        
        with col_info:
            st.markdown("""
            <div class='info-card'>
                <h4>🤖 Рекомендации AI</h4>
                <p>Ваша выручка стабильна. Попробуйте проанализировать раздел <b>"Автоцены"</b> для оптимизации остатков на складах.</p>
            </div>
            """, unsafe_allow_html=True)
            
            # Новый виджет: Критические остатки
            try:
                from pricing_strategy import PricingEngine
                engine = PricingEngine(
                    products_mgr=st.session_state.agent.products,
                    analytics_mgr=st.session_state.agent.analytics,
                    inventory_mgr=st.session_state.agent.inventory,
                    strategies=[]
                )
                contexts = engine._build_contexts()
                critical = [c for c in contexts if c.days_of_stock < 7 and c.stock_total > 0]
                
                if critical:
                    st.error(f"⚠️ **Критические остатки ({len(critical)})**")
                    for c in critical[:3]:
                        st.write(f"❌ {c.vendor_code}: хватит на **{c.days_of_stock}** дн.")
                    if len(critical) > 3:
                        st.write(f"...и еще {len(critical)-3} товаров")
                else:
                    st.success("✅ Всех товаров достаточно (запас > 7 дней)")
            except:
                pass
        
        # Quick actions in modern grid
        st.markdown("### ⚡ Быстрые действия")
        
        col1, col2, col3, col4 = st.columns(4)
        
        with col1:
            if st.button("📦 Показать товары", use_container_width=True, key="qa_products"):
                st.session_state.quick_action = "products"
        
        with col2:
            if st.button("💰 Отчет по выручке", use_container_width=True, key="qa_revenue"):
                st.session_state.quick_action = "revenue"
        
        with col3:
            if st.button("🔥 Топ продаж", use_container_width=True, key="qa_top"):
                st.session_state.quick_action = "top"
        
        with col4:
            if st.button("📢 Реклама", use_container_width=True, key="qa_ads"):
                st.session_state.quick_action = "campaigns"
        
        # Execute quick action
        if st.session_state.get('quick_action'):
            _render_quick_action()
    
    with tab_ozon:
        st.info("🔵 Интеграция с Ozon находится в разработке.")

def _render_quick_action():
    """Вспомогательная функция для отрисовка результатов быстрых действий"""
    action = st.session_state.quick_action
    with st.spinner(f"Выполнение: {action}..."):
        try:
            if action == "products":
                products = st.session_state.agent.products.get_all_products(limit=50)
                if products:
                    st.success(f"✅ Загружено {len(products)} товаров")
                    df_data = []
                    for p in products:
                        # Безопасное получение цены из вложенных структур
                        price = 0
                        if hasattr(p, 'sizes') and p.sizes:
                            price = getattr(p.sizes[0], 'price', 0)
                        elif isinstance(p, dict) and 'sizes' in p and p['sizes']:
                            price = p['sizes'][0].get('price', 0)
                            
                        df_data.append({
                            'Артикул': getattr(p, 'nm_id', p.get('nm_id') if isinstance(p, dict) else 'Н/Д'),
                            'Название': (getattr(p, 'title', p.get('title', '')) or '')[:50],
                            'Цена': price,
                            'Бренд': getattr(p, 'brand', p.get('brand', ''))
                        })
                    st.dataframe(pd.DataFrame(df_data), use_container_width=True)
                else:
                    st.info("Каталог пуст.")
                    
            elif action == "revenue":
                revenue = st.session_state.agent.analytics.calculate_revenue(days=30)
                st.success(f"📊 Отчет за 30 дней")
                c1, c2, c3 = st.columns(3)
                c1.metric("💰 Выручка", f"{revenue.get('total_revenue', 0):,.0f} ₽")
                c2.metric("📦 Продаж", f"{revenue.get('total_sales', 0)}")
                c3.metric("📈 Средний чек", f"{revenue.get('average_check', 0):,.0f} ₽")
                
            elif action == "top":
                top = st.session_state.agent.analytics.get_top_products(days=30, limit=10)
                if top:
                    df = pd.DataFrame(top)
                    fig = px.bar(df, x='name', y='revenue', title='Топ 10 товаров')
                    st.plotly_chart(fig, use_container_width=True)
                else:
                    st.info("Нет данных")
                    
            elif action == "campaigns":
                campaigns = st.session_state.agent.advertising.get_campaigns()
                if campaigns:
                    st.dataframe(pd.DataFrame(campaigns), use_container_width=True)
                else:
                    st.info("Нет активных кампаний")
                    
        except Exception as e:
            st.error(f"❌ Ошибка действия: {str(e)}")
            logger.error(f"Quick action error: {e}")
    
    # Очищаем действие после выполнения
    if 'quick_action' in st.session_state:
        del st.session_state.quick_action
