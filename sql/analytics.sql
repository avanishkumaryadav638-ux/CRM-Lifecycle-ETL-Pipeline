-- CRM Lifecycle ETL Warehouse Analytics Queries
-- Target Database: output/crm_warehouse.db (SQLite)

-- ============================================================================
-- 1. Number of leads by lifecycle stage
-- ============================================================================
SELECT
    lifecycle_stage,
    COUNT(*) AS lead_count,
    ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM lifecycle_classifications), 2) AS pct_of_clean_leads,
    ROUND(AVG(lead_score), 2) AS avg_lead_score
FROM lifecycle_classifications
GROUP BY lifecycle_stage
ORDER BY lead_count DESC, lifecycle_stage ASC;


-- ============================================================================
-- 2. Team workload by team and priority
-- ============================================================================
SELECT
    team_owner,
    priority,
    COUNT(*) AS assigned_leads
FROM team_assignments
GROUP BY team_owner, priority
ORDER BY
    team_owner ASC,
    CASE priority
        WHEN 'High' THEN 1
        WHEN 'Medium' THEN 2
        WHEN 'Low' THEN 3
        ELSE 4
    END;


-- ============================================================================
-- 3. Customer lifetime value (CLV) for customers in the renewal window (0-60d)
-- Note: Uses each customer's latest contract_end_date relative to as_of_date
--       stored in lifecycle_classifications. Shows both Renewals-routed and
--       Service-held (open ticket) renewal-window customers.
-- ============================================================================
WITH customer_orders AS (
    SELECT
        lead_id,
        COUNT(*) AS order_count,
        ROUND(SUM(amount), 2) AS customer_lifetime_value,
        MAX(contract_end_date) AS latest_contract_end_date
    FROM orders
    GROUP BY lead_id
)
SELECT
    l.lead_id,
    l.company,
    l.country,
    co.order_count,
    co.customer_lifetime_value AS clv,
    co.latest_contract_end_date,
    CAST(JULIANDAY(co.latest_contract_end_date) - JULIANDAY(lc.as_of_date) AS INTEGER) AS days_to_renewal,
    lc.lifecycle_stage,
    ta.team_owner,
    ta.priority
FROM customer_orders co
JOIN leads l ON l.lead_id = co.lead_id
JOIN lifecycle_classifications lc ON lc.lead_id = co.lead_id
JOIN team_assignments ta ON ta.lead_id = co.lead_id
WHERE JULIANDAY(co.latest_contract_end_date) - JULIANDAY(lc.as_of_date) BETWEEN 0 AND 60
ORDER BY clv DESC, days_to_renewal ASC;


-- ============================================================================
-- 4. Lead source with the best share of SQL-or-better
-- ============================================================================
SELECT
    l.source,
    COUNT(*) AS total_clean_leads,
    SUM(lc.is_sql_or_better) AS sql_or_better_leads,
    ROUND(100.0 * SUM(lc.is_sql_or_better) / COUNT(*), 2) AS sql_or_better_pct
FROM leads l
JOIN lifecycle_classifications lc ON lc.lead_id = l.lead_id
GROUP BY l.source
ORDER BY sql_or_better_pct DESC, sql_or_better_leads DESC;


-- ============================================================================
-- 5. High-severity open-ticket customers ranked by customer value (CLV)
-- Note: Unresolved statuses include Open, Pending, and Escalated.
-- ============================================================================
WITH customer_clv AS (
    SELECT
        lead_id,
        ROUND(SUM(amount), 2) AS clv,
        MAX(contract_end_date) AS latest_contract_end_date
    FROM orders
    GROUP BY lead_id
)
SELECT
    l.lead_id,
    l.company,
    t.ticket_id,
    t.status AS ticket_status,
    t.severity,
    t.opened_date,
    COALESCE(cc.clv, 0.0) AS clv,
    cc.latest_contract_end_date,
    lc.lifecycle_stage,
    ta.team_owner,
    ta.priority
FROM tickets t
JOIN leads l ON l.lead_id = t.lead_id
LEFT JOIN customer_clv cc ON cc.lead_id = t.lead_id
JOIN lifecycle_classifications lc ON lc.lead_id = t.lead_id
JOIN team_assignments ta ON ta.lead_id = t.lead_id
WHERE t.severity = 'High'
  AND t.status IN ('Open', 'Pending', 'Escalated')
ORDER BY clv DESC, t.opened_date ASC;
