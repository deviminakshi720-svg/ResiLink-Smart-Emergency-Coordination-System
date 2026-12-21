
import sqlite3
import os

from tabulate import tabulate

# Database location
DB_PATH = r"C:\SE_OEP\resilink.db"


def show_database():
    # Check whether database exists
    if not os.path.exists(DB_PATH):
        print("\nERROR: Database file not found!")
        print("Expected location:", DB_PATH)
        return

    connection = sqlite3.connect(DB_PATH)
    cursor = connection.cursor()

    try:
        # Get all table names
        cursor.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name NOT LIKE 'sqlite_%'
            ORDER BY name
        """)

        tables = [row[0] for row in cursor.fetchall()]

        print("\n" + "=" * 75)
        print("                 RESILINK DATABASE VIEWER")
        print("=" * 75)
        print("Database:", DB_PATH)
        print("Total tables:", len(tables))

        if not tables:
            print("\nNo tables found in the database.")
            return

        # Display each table separately
        for number, table in enumerate(tables, start=1):
            print("\n")
            print("-" * 75)
            print(f"TABLE {number}: {table.upper()}")
            print("-" * 75)

            # Safely quote the table name
            safe_table = '"' + table.replace('"', '""') + '"'

            cursor.execute(f"PRAGMA table_info({safe_table})")
            columns = [row[1] for row in cursor.fetchall()]

            cursor.execute(f"SELECT COUNT(*) FROM {safe_table}")
            total_records = cursor.fetchone()[0]

            print("Total records:", total_records)

            if total_records == 0:
                print("\nThis table is currently empty.")
                continue

            cursor.execute(f"SELECT * FROM {safe_table}")
            rows = cursor.fetchall()

            print()
            print(tabulate(
                rows,
                headers=columns,
                tablefmt="grid",
                maxcolwidths=25
            ))

        print("\n" + "=" * 75)
        print("             END OF DATABASE REPORT")
        print("=" * 75)

    except sqlite3.Error as error:
        print("\nDatabase error:", error)

    finally:
        connection.close()


if __name__ == "__main__":
    show_database()
