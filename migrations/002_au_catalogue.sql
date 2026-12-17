-- Step 3.2: Australian branded products and retailer listings, linked to the Step 3.1 concepts (products).
-- Forward-only: applied on top of 001 by `seed` or `import-au`, so an existing seeded database keeps its data.

-- One brand, product line and variant. Every size of it is a listing below, never a separate product.
CREATE TABLE branded_products (
    id         text PRIMARY KEY CHECK (id ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    concept_id text NOT NULL REFERENCES products (id), -- no cascade: a concept reseed can never drop branded data
    brand      text NOT NULL,
    line       text,
    variant    text,
    name       text NOT NULL UNIQUE,
    aliases    text[] NOT NULL,
    claims     text[] NOT NULL, -- label claims a listing title supports, e.g. 'gluten free'
    -- 'english' weights: A the product's own words and its listing titles, D its concept's name, aliases and uses.
    search_tsv tsvector,
    UNIQUE NULLS NOT DISTINCT (brand, line, variant)
);
CREATE INDEX branded_products_search_tsv_idx ON branded_products USING gin (search_tsv);

-- One retailer's pack. The retailer's own item ID is the identity, never the title.
CREATE TABLE listings (
    retailer         text NOT NULL,
    retailer_item_id text NOT NULL,
    product_id       text NOT NULL REFERENCES branded_products (id),
    title            text NOT NULL, -- exact retailer wording, without the pack suffix
    pack_quantity    integer NOT NULL CHECK (pack_quantity > 0),
    pack_unit        text NOT NULL CHECK (pack_unit IN ('g', 'ml', 'each')),
    source_url       text NOT NULL,
    supplied_on      date, -- observed in evidence supplied with the brief
    rechecked_on     date, -- loaded and matched by our own check
    evidence         text GENERATED ALWAYS AS (CASE WHEN rechecked_on IS NULL THEN 'supplied' ELSE 'rechecked' END) STORED,
    PRIMARY KEY (retailer, retailer_item_id),
    CHECK (supplied_on IS NOT NULL OR rechecked_on IS NOT NULL)
);
CREATE INDEX listings_product_id_idx ON listings (product_id);

-- One vector per branded product. `version` names model, revision and text format; search reads only the current one.
CREATE TABLE branded_embeddings (
    product_id text PRIMARY KEY REFERENCES branded_products (id),
    version    text NOT NULL,
    input_hash text NOT NULL, -- sha256 of the embedded text, which inherits its concept's description and uses
    embedding  vector(384) NOT NULL
);
