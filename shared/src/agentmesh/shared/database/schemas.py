ENGINE_LG_PG_SCHEMA = "langgraph_pg"
PRODUCT_A_SCHEMA = "product_a"

ALL_SCHEMAS = [ENGINE_LG_PG_SCHEMA, PRODUCT_A_SCHEMA]

PG_NOTIFY_CHANNELS = {
    "langgraph_pg": {
        "new_run": "lg_pg_new_run",
        "run_event": "lg_pg_run_event",
    },
}
