#!/usr/bin/env python3
"""
Database Migration Script: vendor_limits
========================================
Creates or updates the `vendor_limits` table used by the Vendor Management feature
to set daily amount limits and toggle status for Payin and Payout APIs/Vendors.

Usage:
    python migrate_vendor_limits.py

Requirements:
    - MySQL / MariaDB connection configured in .env or config.py
    - pymysql package installed
"""

import sys
import pymysql
from pymysql.cursors import DictCursor
from config import Config

def get_connection():
    """Establish and return database connection using Config settings."""
    try:
        return pymysql.connect(
            host=Config.DB_HOST,
            user=Config.DB_USER,
            password=Config.DB_PASSWORD,
            database=Config.DB_NAME,
            charset='utf8mb4',
            cursorclass=DictCursor,
            autocommit=True
        )
    except Exception as e:
        print(f"❌ Failed to connect to MySQL database '{Config.DB_NAME}' on '{Config.DB_HOST}': {e}")
        return None

def run_migration():
    """Execute idempotent migration for vendor_limits table."""
    print("=" * 70)
    print(" 🚀 PAYFLUX DATABASE MIGRATION: VENDOR LIMITS TABLE")
    print("=" * 70)
    print(f" Target Database : {Config.DB_NAME}")
    print(f" Database Host   : {Config.DB_HOST}")
    print(f" Target Table    : vendor_limits")
    print("-" * 70)

    connection = get_connection()
    if not connection:
        sys.exit(1)

    try:
        with connection.cursor() as cursor:
            # 1. Set session timezone to IST (+05:30)
            cursor.execute("SET time_zone = '+05:30'")

            # 2. Check if table already exists
            cursor.execute("""
                SELECT COUNT(*) AS table_count
                FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = %s
                  AND TABLE_NAME = 'vendor_limits'
            """, (Config.DB_NAME,))
            table_exists = cursor.fetchone()['table_count'] > 0

            if not table_exists:
                print("📋 Table 'vendor_limits' does not exist. Creating table...")
                cursor.execute("""
                    CREATE TABLE `vendor_limits` (
                      `id` INT NOT NULL AUTO_INCREMENT,
                      `service_type` ENUM('PAYIN', 'PAYOUT') CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL,
                      `pg_partner` VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL,
                      `daily_limit` DECIMAL(15, 2) NOT NULL DEFAULT '0.00',
                      `is_active` TINYINT(1) NOT NULL DEFAULT '1',
                      `created_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                      `updated_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                      PRIMARY KEY (`id`),
                      UNIQUE KEY `unique_service_partner` (`service_type`, `pg_partner`),
                      KEY `idx_service_partner_active` (`service_type`, `pg_partner`, `is_active`)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
                """)
                print("✅ Successfully created 'vendor_limits' table.")
            else:
                print("ℹ️  Table 'vendor_limits' already exists. Verifying columns and indexes...")

                # Check and add any missing columns (future-proofing)
                cursor.execute("""
                    SELECT COLUMN_NAME
                    FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = %s
                      AND TABLE_NAME = 'vendor_limits'
                """, (Config.DB_NAME,))
                existing_cols = {row['COLUMN_NAME'] for row in cursor.fetchall()}

                expected_cols = {
                    'id': "ALTER TABLE `vendor_limits` ADD COLUMN `id` INT NOT NULL AUTO_INCREMENT PRIMARY KEY FIRST",
                    'service_type': "ALTER TABLE `vendor_limits` ADD COLUMN `service_type` ENUM('PAYIN', 'PAYOUT') CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL AFTER `id`",
                    'pg_partner': "ALTER TABLE `vendor_limits` ADD COLUMN `pg_partner` VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL AFTER `service_type`",
                    'daily_limit': "ALTER TABLE `vendor_limits` ADD COLUMN `daily_limit` DECIMAL(15, 2) NOT NULL DEFAULT '0.00' AFTER `pg_partner`",
                    'is_active': "ALTER TABLE `vendor_limits` ADD COLUMN `is_active` TINYINT(1) NOT NULL DEFAULT '1' AFTER `daily_limit`",
                    'created_at': "ALTER TABLE `vendor_limits` ADD COLUMN `created_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER `is_active`",
                    'updated_at': "ALTER TABLE `vendor_limits` ADD COLUMN `updated_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP AFTER `created_at`",
                }

                for col_name, alter_stmt in expected_cols.items():
                    if col_name not in existing_cols:
                        print(f"  ➕ Adding missing column '{col_name}'...")
                        cursor.execute(alter_stmt)
                        print(f"  ✓ Column '{col_name}' added.")

                # Check unique constraint
                cursor.execute("""
                    SELECT INDEX_NAME
                    FROM information_schema.STATISTICS
                    WHERE TABLE_SCHEMA = %s
                      AND TABLE_NAME = 'vendor_limits'
                      AND INDEX_NAME = 'unique_service_partner'
                """, (Config.DB_NAME,))
                if not cursor.fetchone():
                    print("  ➕ Adding unique index 'unique_service_partner'...")
                    cursor.execute("""
                        ALTER TABLE `vendor_limits`
                        ADD UNIQUE KEY `unique_service_partner` (`service_type`, `pg_partner`)
                    """)
                    print("  ✓ Unique index added.")

                # Check composite index
                cursor.execute("""
                    SELECT INDEX_NAME
                    FROM information_schema.STATISTICS
                    WHERE TABLE_SCHEMA = %s
                      AND TABLE_NAME = 'vendor_limits'
                      AND INDEX_NAME = 'idx_service_partner_active'
                """, (Config.DB_NAME,))
                if not cursor.fetchone():
                    print("  ➕ Adding lookup index 'idx_service_partner_active'...")
                    cursor.execute("""
                        ALTER TABLE `vendor_limits`
                        ADD KEY `idx_service_partner_active` (`service_type`, `pg_partner`, `is_active`)
                    """)
                    print("  ✓ Lookup index added.")

            # 3. Verification & Structure Inspection
            print("-" * 70)
            print("🔍 Table Structure Verification:")
            cursor.execute("""
                SELECT 
                    COLUMN_NAME, 
                    COLUMN_TYPE, 
                    IS_NULLABLE, 
                    COLUMN_DEFAULT, 
                    COLUMN_KEY
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = %s
                  AND TABLE_NAME = 'vendor_limits'
                ORDER BY ORDINAL_POSITION
            """, (Config.DB_NAME,))
            columns = cursor.fetchall()
            for col in columns:
                key_type = f" [{col['COLUMN_KEY']}]" if col['COLUMN_KEY'] else ""
                default_val = f" DEFAULT {col['COLUMN_DEFAULT']}" if col['COLUMN_DEFAULT'] is not None else ""
                print(f"  • {col['COLUMN_NAME']:<16} : {col['COLUMN_TYPE']:<20} (Null: {col['IS_NULLABLE']}){default_val}{key_type}")

            # 4. Count existing records
            cursor.execute("SELECT COUNT(*) AS total_count FROM `vendor_limits`")
            count = cursor.fetchone()['total_count']
            print("-" * 70)
            print(f"📊 Current row count in 'vendor_limits': {count} records")

            # 5. Quick Test Query to ensure permissions and syntax
            cursor.execute("""
                SELECT id, service_type, pg_partner, daily_limit, is_active, updated_at
                FROM `vendor_limits`
                LIMIT 5
            """)
            sample = cursor.fetchall()
            if sample:
                print("📋 Sample records:")
                for r in sample:
                    status = "ACTIVE" if r['is_active'] else "INACTIVE"
                    print(f"  - [{r['service_type']}] {r['pg_partner']}: Limit ₹{float(r['daily_limit']):,.2f} ({status})")
            else:
                print("ℹ️  Table is ready and clean (limits will be saved as configured in admin UI or API).")

            print("=" * 70)
            print("🎉 MIGRATION COMPLETED SUCCESSFULLY!")
            print("=" * 70)
            return True

    except Exception as e:
        print(f"\n❌ Migration failed with error: {e}")
        return False
    finally:
        connection.close()

if __name__ == "__main__":
    success = run_migration()
    sys.exit(0 if success else 1)
