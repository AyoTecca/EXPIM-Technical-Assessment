-- Sales revenue and marketplace expenses per product and marketplace for a period.
-- Expenses are collapsed to one row per sale BEFORE the join, so joining them
-- can never multiply revenue or quantity.
WITH period_sales AS (
    SELECT id, product_id, marketplace_id, quantity, unit_price_kopecks
    FROM sales
    WHERE sale_date BETWEEN :start AND :end
),
expenses_per_sale AS (
    SELECT e.sale_id,
           SUM(CASE WHEN e.expense_type = 'commission'  THEN e.amount_kopecks ELSE 0 END) AS commission,
           SUM(CASE WHEN e.expense_type = 'logistics'   THEN e.amount_kopecks ELSE 0 END) AS logistics,
           SUM(CASE WHEN e.expense_type = 'advertising' THEN e.amount_kopecks ELSE 0 END) AS advertising
    FROM sale_expenses AS e
    JOIN period_sales AS s ON s.id = e.sale_id
    GROUP BY e.sale_id
)
SELECT s.product_id,
       s.marketplace_id,
       SUM(s.quantity)                         AS quantity,
       SUM(s.quantity * s.unit_price_kopecks)  AS revenue,
       SUM(COALESCE(x.commission, 0))          AS commission,
       SUM(COALESCE(x.logistics, 0))           AS logistics,
       SUM(COALESCE(x.advertising, 0))         AS advertising
FROM period_sales AS s
LEFT JOIN expenses_per_sale AS x ON x.sale_id = s.id
GROUP BY s.product_id, s.marketplace_id
ORDER BY s.product_id, s.marketplace_id;
