-- Demo e-commerce schema. All data is fictional.
-- Comments are surfaced to the model through schema introspection.
--
-- The data is deliberately a little messy, the way real shop data is:
-- shared customer names, unknown countries, prices that changed over time,
-- discounts, discontinued products, a legacy status spelling and partial refunds.
-- Every trap is documented in a comment below, so a careful reader can avoid it.

CREATE TABLE customers (
    id          serial PRIMARY KEY,
    name        text        NOT NULL,
    email       text        NOT NULL UNIQUE,
    country     text,
    created_at  timestamptz NOT NULL
);
COMMENT ON TABLE customers IS 'People who have an account in the store';
COMMENT ON COLUMN customers.name IS 'Full name. Not unique: different customers can share a name, so identify a customer by id or email';
COMMENT ON COLUMN customers.email IS 'Unique per customer';
COMMENT ON COLUMN customers.country IS 'ISO 3166-1 alpha-2 code, e.g. AR, US, ES. NULL when unknown';

CREATE TABLE products (
    id               serial PRIMARY KEY,
    name             text          NOT NULL,
    category         text          NOT NULL,
    price            numeric(10,2) NOT NULL CHECK (price >= 0),
    discontinued_at  timestamptz
);
COMMENT ON COLUMN products.category IS 'One of: electronics, books, home, toys, sports';
COMMENT ON COLUMN products.price IS 'Current list price in USD. Prices have changed over time; use order_items.unit_price for what customers actually paid';
COMMENT ON COLUMN products.discontinued_at IS 'When the product was removed from the catalogue; NULL if it is still for sale. Older orders can still contain discontinued products';

CREATE TABLE orders (
    id           serial PRIMARY KEY,
    customer_id  int         NOT NULL REFERENCES customers(id),
    status       text        NOT NULL,
    ordered_at   timestamptz NOT NULL,
    shipped_at   timestamptz
);
COMMENT ON COLUMN orders.status IS 'One of: pending, shipped, delivered, cancelled. Orders placed before July 2023 use the legacy spelling ''canceled'' for cancelled orders';
COMMENT ON COLUMN orders.shipped_at IS 'When the order left the warehouse; NULL for pending and cancelled orders';

CREATE TABLE order_items (
    order_id    int           NOT NULL REFERENCES orders(id),
    product_id  int           NOT NULL REFERENCES products(id),
    quantity    int           NOT NULL CHECK (quantity > 0),
    unit_price  numeric(10,2) NOT NULL,
    PRIMARY KEY (order_id, product_id)
);
COMMENT ON TABLE order_items IS 'Lines of an order. Order revenue is sum(quantity * unit_price), before refunds';
COMMENT ON COLUMN order_items.unit_price IS 'Price in USD actually paid per unit, after any discount';

CREATE TABLE refunds (
    id           serial PRIMARY KEY,
    order_id     int           NOT NULL REFERENCES orders(id),
    amount       numeric(10,2) NOT NULL CHECK (amount > 0),
    refunded_at  timestamptz   NOT NULL,
    reason       text          NOT NULL
);
COMMENT ON TABLE refunds IS 'Money returned to customers for delivered orders. An order can have several partial refunds. Net revenue is order revenue minus refunds';
COMMENT ON COLUMN refunds.reason IS 'One of: damaged, late, wrong_item, changed_mind';

CREATE INDEX ON orders (customer_id);
CREATE INDEX ON orders (ordered_at);
CREATE INDEX ON order_items (product_id);
CREATE INDEX ON refunds (order_id);
