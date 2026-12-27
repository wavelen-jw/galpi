-- One row per pricing basis, not per prompt. Costs without a provider report
-- can be valued at the configured rate for the month, including after import.
CREATE TABLE galpi_model_usage (
    month text NOT NULL,
    account_id text NOT NULL,
    org text NOT NULL,
    model text NOT NULL,
    long_context boolean NOT NULL,
    basis text NOT NULL CHECK (basis IN ('reported','estimate','tokens','unknown')),
    calls bigint NOT NULL,
    input_tokens bigint NOT NULL,
    cached_tokens bigint NOT NULL,
    cache_write_tokens bigint NOT NULL,
    cache_write_12h_tokens bigint NOT NULL,
    output_tokens bigint NOT NULL,
    reasoning_tokens bigint NOT NULL,
    total_tokens bigint NOT NULL,
    missing_usage bigint NOT NULL,
    cost_usd numeric NOT NULL,
    PRIMARY KEY (month, account_id, org, model, long_context, basis)
);
