-- ============================================================================
-- Migration: Create vendor_limits table for Payin & Payout API Vendor Management
-- Description: Stores daily amount limits and active toggles for routing vendors.
-- Date: 2026-10-25
-- Engine: InnoDB, Charset: utf8mb4, Collation: utf8mb4_general_ci
-- ============================================================================

-- Step 1: Create the vendor_limits table if it does not already exist
CREATE TABLE IF NOT EXISTS `vendor_limits` (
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

-- Step 2: Verification Query
SELECT 
    TABLE_NAME, 
    TABLE_ROWS, 
    ENGINE, 
    TABLE_COLLATION 
FROM information_schema.TABLES 
WHERE TABLE_SCHEMA = DATABASE() 
  AND TABLE_NAME = 'vendor_limits';

-- Step 3: Verify Table Columns
SELECT 
    COLUMN_NAME, 
    COLUMN_TYPE, 
    IS_NULLABLE, 
    COLUMN_DEFAULT, 
    COLUMN_KEY 
FROM information_schema.COLUMNS 
WHERE TABLE_SCHEMA = DATABASE() 
  AND TABLE_NAME = 'vendor_limits'
ORDER BY ORDINAL_POSITION;
