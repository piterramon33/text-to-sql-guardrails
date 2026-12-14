-- Deterministic fictional data. Run with:  psql -v scale=<n> -f seed.sql
-- scale=1 gives ~200 customers / ~1,000 orders (sandbox); scale=50 gives ~10k / ~50k (target).
--
-- The messy parts (all documented in schema.sql comments) are placed by id arithmetic,
-- so they land in the same rows at every run:
--   * customer names repeat (20 first names x 25 last names); emails stay unique
--   * every 37th customer has no country
--   * every 8th product (id % 8 = 3) was discontinued in autumn 2024
--   * prices rose 10% on 2024-07-01, and some order lines got a 10-30% discount
--   * cancelled orders placed before July 2023 use the legacy spelling 'canceled'
--   * shipped and delivered orders have a shipped_at; pending and cancelled ones do not
--   * some delivered orders have one or two partial refunds, a few a full refund

SELECT setseed(0.42);

INSERT INTO products (name, category, price, discontinued_at)
SELECT
    initcap(adj) || ' ' || noun,
    cat,
    round((5 + random() * 495)::numeric, 2),
    NULL
FROM (VALUES
    ('electronics', 'headphones'), ('electronics', 'keyboard'), ('electronics', 'monitor'),
    ('electronics', 'webcam'),     ('books', 'novel'),          ('books', 'cookbook'),
    ('books', 'atlas'),            ('home', 'lamp'),            ('home', 'kettle'),
    ('home', 'rug'),               ('toys', 'puzzle'),          ('toys', 'robot kit'),
    ('sports', 'yoga mat'),        ('sports', 'water bottle'),  ('sports', 'running shoes')
) AS p(cat, noun)
CROSS JOIN (VALUES ('basic'), ('premium'), ('compact'), ('deluxe')) AS a(adj);

UPDATE products
SET discontinued_at = timestamptz '2024-09-01' + id * interval '1 day'
WHERE id % 8 = 3;

INSERT INTO customers (name, email, country, created_at)
SELECT
    first || ' ' || last,
    lower(first) || '.' || lower(last) || g || '@example.com',
    country,
    created_at
FROM (
    SELECT
        g,
        (ARRAY['Ana','Ben','Carla','David','Elena','Felipe','Grace','Hugo','Irene','Jorge',
               'Karin','Lucas','Maria','Nico','Olga','Pablo','Rosa','Sam','Tomas','Valeria'])
            [1 + floor(random() * 20)::int] AS first,
        (ARRAY['Garcia','Smith','Lopez','Muller','Rossi','Silva','Martin','Brown','Perez','Gomez',
               'Dubois','Fernandez','Costa','Wilson','Diaz','Moreau','Schmidt','Romero','Torres','Walker',
               'Alvarez','Ruiz','Taylor','Santos','Ortiz'])
            [1 + floor(random() * 25)::int] AS last,
        CASE WHEN g % 37 = 0 THEN NULL
             ELSE (ARRAY['AR','US','ES','MX','BR','DE','FR','GB','CL','UY'])[1 + floor(random() * 10)::int]
        END AS country,
        timestamptz '2023-01-01' + random() * interval '700 days' AS created_at
    FROM generate_series(1, 200 * :scale) AS g
) AS c;

INSERT INTO orders (customer_id, status, ordered_at)
SELECT
    c.id,
    (ARRAY['delivered','delivered','delivered','shipped','pending','cancelled'])
        [1 + floor(random() * 6)::int],
    c.created_at + random() * interval '300 days'
FROM customers c
CROSS JOIN generate_series(1, 5) AS n
WHERE random() < 0.95;

-- Legacy spelling used by the old order system.
UPDATE orders SET status = 'canceled'
WHERE status = 'cancelled' AND ordered_at < timestamptz '2023-07-01';

UPDATE orders
SET shipped_at = ordered_at + (1 + id % 6) * interval '1 day' + (id % 24) * interval '1 hour'
WHERE status IN ('shipped', 'delivered');

-- Only products still for sale when the order was placed. The price paid is the list
-- price, 10% lower before the 2024-07-01 price rise, minus a 10-30% discount on some lines.
INSERT INTO order_items (order_id, product_id, quantity, unit_price)
SELECT DISTINCT ON (o.id, p.id)
    o.id,
    p.id,
    1 + floor(random() * 3)::int,
    round(
        p.price
        * CASE WHEN o.ordered_at < timestamptz '2024-07-01' THEN 0.9 ELSE 1 END
        * CASE WHEN (o.id + p.id) % 5 = 0 THEN 1 - (o.id % 3 + 1) * 0.1 ELSE 1 END,
        2)
FROM orders o
CROSS JOIN LATERAL (
    SELECT id, price FROM products
    WHERE discontinued_at IS NULL OR discontinued_at > o.ordered_at
    ORDER BY random() LIMIT 1 + floor(random() * 3)::int
) AS p;

-- Refunds on delivered orders: one partial refund on every 12th order, a second
-- 10% refund on some of those, and a full refund on every 36th.
WITH totals AS (
    SELECT o.id, o.shipped_at, sum(oi.quantity * oi.unit_price) AS total
    FROM orders o JOIN order_items oi ON oi.order_id = o.id
    WHERE o.status = 'delivered' AND o.id % 12 = 5
    GROUP BY o.id, o.shipped_at
)
INSERT INTO refunds (order_id, amount, refunded_at, reason)
SELECT id, amount, refunded_at, reason
FROM (
    SELECT
        id,
        round(total * CASE WHEN id % 36 = 5 THEN 1 ELSE 0.2 + (id % 5) * 0.1 END, 2) AS amount,
        shipped_at + (3 + id % 20) * interval '1 day' AS refunded_at,
        (ARRAY['damaged','late','wrong_item','changed_mind'])[1 + (id / 12) % 4] AS reason
    FROM totals
    UNION ALL
    SELECT
        id,
        round(total * 0.1, 2),
        shipped_at + (10 + id % 20) * interval '1 day',
        (ARRAY['damaged','late','wrong_item','changed_mind'])[1 + (id / 12 + 1) % 4]
    FROM totals
    WHERE id % 24 = 5 AND id % 36 <> 5
) AS r
ORDER BY id, refunded_at;

ANALYZE;
