-- Step 3.1: the seed catalogue, a weighted full-text field and one embedding per product.
-- Applied once by `python -m shopping_assistant.retrieval seed` (recorded in schema_migrations).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE products (
    id          text PRIMARY KEY CHECK (id ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    name        text NOT NULL UNIQUE,
    category    text NOT NULL,
    subcategory text NOT NULL,
    description text NOT NULL,
    aliases     text[] NOT NULL,
    uses        text[] NOT NULL,
    attributes  jsonb NOT NULL,
    pack_size   text NOT NULL,
    -- 'english' weights: A name and aliases, B category, C description and attributes, D uses.
    search_tsv  tsvector NOT NULL
);
CREATE INDEX products_search_tsv_idx ON products USING gin (search_tsv);

-- Model, revision and text format are stored once, so vectors of two versions can never sit side by side.
CREATE TABLE embedding_version (
    singleton      boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    model_id       text NOT NULL,
    model_revision text NOT NULL,
    text_format    text NOT NULL,
    dims           integer NOT NULL
);

-- No approximate index: at this size every query is an exact cosine scan.
CREATE TABLE product_embeddings (
    product_id text PRIMARY KEY REFERENCES products (id) ON DELETE CASCADE,
    input_hash text NOT NULL, -- sha256 of the embedded product text
    embedding  vector(384) NOT NULL
);
