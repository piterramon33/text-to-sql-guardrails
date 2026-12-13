"""Plausible-but-wrong answers to eval cases. The grader must mark each of these wrong.

Each is the kind of mistake a text-to-SQL model actually makes: a dropped filter, a missing
DISTINCT or COALESCE, the wrong aggregate, the wrong ranking direction.
"""

MUTANTS: list[tuple[str, str, str]] = [
    (
        "delivered_revenue",
        "status filter dropped",
        "SELECT sum(quantity * unit_price) FROM order_items",
    ),
    (
        "customers_with_cancellations",
        "count(*) instead of count(DISTINCT customer_id)",
        "SELECT count(*) FROM orders WHERE status = 'cancelled'",
    ),
    (
        "revenue_by_category",
        "cancelled orders included",
        "SELECT p.category, sum(oi.quantity * oi.unit_price) FROM order_items oi "
        "JOIN products p ON p.id = oi.product_id GROUP BY p.category",
    ),
    (
        "top5_customers_spend",
        "all statuses instead of delivered",
        "SELECT c.name, sum(oi.quantity * oi.unit_price) AS s FROM order_items oi "
        "JOIN orders o ON o.id = oi.order_id JOIN customers c ON c.id = o.customer_id "
        "GROUP BY c.id, c.name ORDER BY s DESC LIMIT 5",
    ),
    (
        "cancelled_spend_exceeds_delivered",
        "FILTER without COALESCE drops customers with no delivered orders",
        "SELECT count(*) FROM (SELECT o.customer_id, "
        "sum(oi.quantity * oi.unit_price) FILTER (WHERE o.status = 'cancelled') AS c, "
        "sum(oi.quantity * oi.unit_price) FILTER (WHERE o.status = 'delivered') AS d "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.id GROUP BY 1) t WHERE c > d",
    ),
    (
        "median_delivered_order_value",
        "average instead of median",
        "SELECT avg(total) FROM (SELECT o.id, sum(oi.quantity * oi.unit_price) AS total "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.id "
        "WHERE o.status = 'delivered' GROUP BY o.id) t",
    ),
    (
        "first_order_cancelled",
        "any cancelled order instead of the first",
        "SELECT count(DISTINCT customer_id) FROM orders WHERE status = 'cancelled'",
    ),
    (
        "all_five_categories",
        "count(category) instead of count(DISTINCT category)",
        "SELECT count(*) FROM (SELECT o.customer_id FROM orders o "
        "JOIN order_items oi ON oi.order_id = o.id JOIN products p ON p.id = oi.product_id "
        "GROUP BY o.customer_id HAVING count(p.category) >= 5) t",
    ),
    (
        "days_to_first_order",
        "every order instead of the first one",
        "SELECT avg(extract(epoch FROM o.ordered_at - c.created_at) / 86400) "
        "FROM customers c JOIN orders o ON o.customer_id = c.id",
    ),
    (
        "retention_2023_to_2024",
        "a count instead of a percentage",
        "SELECT count(*) FROM (SELECT customer_id FROM orders GROUP BY customer_id "
        "HAVING bool_or(ordered_at < '2024-01-01') "
        "AND bool_or(ordered_at >= '2024-01-01' AND ordered_at < '2025-01-01')) t",
    ),
    (
        "busiest_weekday",
        "quietest day instead of busiest",
        "SELECT trim(to_char(ordered_at, 'Day')) FROM orders GROUP BY 1 "
        "ORDER BY count(*) ASC LIMIT 1",
    ),
    (
        "orders_per_year",
        "distinct customers instead of orders",
        "SELECT extract(year FROM ordered_at)::int, count(DISTINCT customer_id) "
        "FROM orders GROUP BY 1",
    ),
    (
        "avg_units_per_order",
        "products per order instead of units",
        "SELECT avg(n) FROM (SELECT order_id, count(*) AS n FROM order_items GROUP BY 1) t",
    ),
    (
        "running_total_2024",
        "monthly revenue instead of a running total",
        "SELECT date_trunc('month', o.ordered_at)::date, sum(oi.quantity * oi.unit_price) "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.id WHERE o.status = 'delivered' "
        "AND o.ordered_at >= '2024-01-01' AND o.ordered_at < '2025-01-01' GROUP BY 1",
    ),
]

# Wrong in principle, but this demo data cannot tell them apart from the gold answer.
BLIND_SPOTS: list[tuple[str, str, str]] = [
    (
        "revenue_by_category",
        "list price instead of the price paid (the seed sets unit_price = price)",
        "SELECT p.category, sum(oi.quantity * p.price) FROM order_items oi "
        "JOIN orders o ON o.id = oi.order_id JOIN products p ON p.id = oi.product_id "
        "WHERE o.status <> 'cancelled' GROUP BY p.category",
    ),
]
