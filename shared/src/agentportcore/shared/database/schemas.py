AGENTPORTCORE_SCHEMA = "agentportcore"
PRODUCT_A_SCHEMA = "product_a"

ALL_SCHEMAS = [AGENTPORTCORE_SCHEMA, PRODUCT_A_SCHEMA]

PG_NOTIFY_CHANNELS = {
    "new_run": "agentportcore_new_run",
    "run_event": "agentportcore_run_event",
    "dag_session_event": "agentportcore_dag_session_event",
    "ingest_queue": "agentportcore_ingest_queue",
}
