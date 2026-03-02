import sqlite3

def migrate():
    conn = sqlite3.connect('wb_cache.db')
    tables_to_fix = ['financial_reports', 'product_costs', 'expenses', 'sessions']
    
    for table in tables_to_fix:
        try:
            # Проверяем наличие колонки user_id
            cursor = conn.execute(f"PRAGMA table_info({table})")
            columns = [row[1] for row in cursor.fetchall()]
            
            if 'user_id' not in columns:
                print(f"Adding user_id to {table}...")
                conn.execute(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER DEFAULT 0")
                conn.commit()
            else:
                print(f"Column user_id already exists in {table}")
        except Exception as e:
            print(f"Error migrating {table}: {e}")
            
    conn.close()

if __name__ == "__main__":
    migrate()
