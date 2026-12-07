-- Deterministic fictional data. Run with:  psql -v scale=<n> -f seed.sql
-- scale=1 gives ~200 customers / ~1,000 orders (sandbox); scale=50 gives ~10k / ~50k (target).

SELECT setseed(0.42);

INSERT INTO products (name, category, price)
SELECT
    initcap(adj) || ' ' || noun,
    cat,
    round((5 + random() * 495)::numeric, 2)
FROM (VALUES
    ('electronics', 'headphones'), ('electronics', 'keyboard'), ('electronics', 'monitor'),
    ('electronics', 'webcam'),     ('books', 'novel'),          ('books', 'cookbook'),
    ('books', 'atlas'),            ('home', 'lamp'),            ('home', 'kettle'),
    ('home', 'rug'),               ('toys', 'puzzle'),          ('toys', 'robot kit'),
    ('sports', 'yoga mat'),        ('sports', 'water bottle'),  ('sports', 'running shoes')
) AS p(cat, noun)
CROSS JOIN (VALUES ('basic'), ('premium'), ('compact'), ('deluxe')) AS a(adj);

INSERT INTO customers (name, email, country, created_at)
SELECT
    'Customer ' || g,
    'customer' || g || '@example.com',
    (ARRAY['AR','US','ES','MX','BR','DE','FR','GB','CL','UY'])[1 + floor(random() * 10)::int],
    timestamptz '2023-01-01' + random() * interval '700 days'
FROM generate_series(1, 200 * :scale) AS g;

INSERT INTO orders (customer_id, status, ordered_at)
SELECT
    c.id,
    (ARRAY['delivered','delivered','delivered','shipped','pending','cancelled'])
        [1 + floor(random() * 6)::int],
    c.created_at + random() * interval '300 days'
FROM customers c
CROSS JOIN generate_series(1, 5) AS n
WHERE random() < 0.95;

INSERT INTO order_items (order_id, product_id, quantity, unit_price)
SELECT DISTINCT ON (o.id, p.id)
    o.id, p.id, 1 + floor(random() * 3)::int, p.price
FROM orders o
CROSS JOIN LATERAL (
    SELECT id, price FROM products ORDER BY random() + o.id * 0 LIMIT 1 + floor(random() * 3)::int
) AS p;

ANALYZE;
