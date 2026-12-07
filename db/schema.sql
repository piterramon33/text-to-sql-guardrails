-- Demo e-commerce schema. All data is fictional.
-- Comments are surfaced to the model through schema introspection.

CREATE TABLE customers (
    id          serial PRIMARY KEY,
    name        text        NOT NULL,
    email       text        NOT NULL UNIQUE,
    country     text        NOT NULL,
    created_at  timestamptz NOT NULL
);
COMMENT ON TABLE customers IS 'People who have an account in the store';
COMMENT ON COLUMN customers.country IS 'ISO 3166-1 alpha-2 code, e.g. AR, US, ES';

CREATE TABLE products (
    id        serial PRIMARY KEY,
    name      text          NOT NULL,
    category  text          NOT NULL,
    price     numeric(10,2) NOT NULL CHECK (price >= 0)
);
COMMENT ON COLUMN products.category IS 'One of: electronics, books, home, toys, sports';
COMMENT ON COLUMN products.price IS 'Current list price in USD';

CREATE TABLE orders (
    id           serial PRIMARY KEY,
    customer_id  int         NOT NULL REFERENCES customers(id),
    status       text        NOT NULL,
    ordered_at   timestamptz NOT NULL
);
COMMENT ON COLUMN orders.status IS 'One of: pending, shipped, delivered, cancelled';

CREATE TABLE order_items (
    order_id    int           NOT NULL REFERENCES orders(id),
    product_id  int           NOT NULL REFERENCES products(id),
    quantity    int           NOT NULL CHECK (quantity > 0),
    unit_price  numeric(10,2) NOT NULL,
    PRIMARY KEY (order_id, product_id)
);
COMMENT ON COLUMN order_items.unit_price IS 'Price in USD at the time of the order';

CREATE INDEX ON orders (customer_id);
CREATE INDEX ON orders (ordered_at);
CREATE INDEX ON order_items (product_id);
