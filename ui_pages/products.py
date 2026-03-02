import streamlit as st
import pandas as pd
import logging

logger = logging.getLogger(__name__)

def render_products_page():
    """Отрисовка страницы товаров"""
    st.markdown("<div class='main-header'>📦 Управление товарами</div>", unsafe_allow_html=True)

    if "agent" not in st.session_state or st.session_state.agent is None:
        st.warning("⚠️ Агент не инициализирован. Пожалуйста, добавьте магазин на главной странице.")
        return

    tab1, tab2, tab3 = st.tabs(["📋 Каталог", "🔍 Поиск", "💰 Цены и скидки"])

    with tab1:
        if st.button("🔄 Загрузить каталог", type="primary", key="load_catalog"):
            with st.spinner("Загрузка товаров..."):
                try:
                    products = st.session_state.agent.products.get_all_products(limit=100)
                    if products:
                        st.success(f"✅ Загружено {len(products)} товаров")
                        df_data = []
                        for p in products:
                            # Безопасное извлечение цены
                            price = p.sizes[0].price if p.sizes else 0
                            df_data.append({
                                'Артикул': getattr(p, 'nm_id', 'Н/Д'),
                                'Название': (getattr(p, 'title', '') or '')[:50],
                                'Артикул продавца': getattr(p, 'vendor_code', 'Н/Д'),
                                'Бренд': getattr(p, 'brand', '') or '',
                                'Цена': price,
                                'Предмет': getattr(p, 'subject_name', '') or ''
                            })
                        st.dataframe(pd.DataFrame(df_data), use_container_width=True)
                    else:
                        st.info("ℹ️ Каталог пуст или не удалось получить данные.")
                except Exception as e:
                    st.error(f"❌ Ошибка загрузки каталога: {str(e)}")
                    logger.error(f"Products page error: {e}")

    with tab2:
        search_query = st.text_input("Поиск товара:", placeholder="Введите артикул или название", key="prod_search")
        if st.button("🔍 Искать", key="prod_search_btn"):
            if search_query:
                with st.spinner("Поиск..."):
                    try:
                        results = st.session_state.agent.products.search_products(search_query)
                        if results:
                            st.json(results[:5])
                        else:
                            st.info("ℹ️ Ничего не найдено")
                    except Exception as e:
                        st.error(f"❌ Ошибка поиска: {str(e)}")

    with tab3:
        st.markdown("#### Изменение цены товара")
        col1, col2, col3 = st.columns(3)
        nm_id = col1.number_input("Артикул (nmID):", min_value=1, value=1, key="price_nm_id")
        new_price = col2.number_input("Новая цена (руб):", min_value=1, value=1000, key="price_val")
        discount = col3.number_input("Скидка (%):", min_value=0, max_value=95, value=0, key="price_disc")

        if st.button("💾 Обновить цену", type="primary", key="update_price_btn"):
            if nm_id:
                with st.spinner("Обновление цены на Wildberries..."):
                    try:
                        result = st.session_state.agent.products.update_price(nm_id, new_price, discount)
                        if result:
                            st.success("✅ Цена успешно обновлена!")
                            st.json(result)
                        else:
                            st.error("❌ Не удалось обновить цену: пустой ответ от API.")
                    except Exception as e:
                        st.error(f"❌ Ошибка обновления цены: {str(e)}")
            else:
                st.warning("⚠️ Пожалуйста, введите корректный артикул (nmID)")
