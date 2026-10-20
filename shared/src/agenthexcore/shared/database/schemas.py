AGENTMESH_SCHEMA = "agenthexcore"
PRODUCT_A_SCHEMA = "product_a"

ALL_SCHEMAS = [AGENTMESH_SCHEMA, PRODUCT_A_SCHEMA]

PG_NOTIFY_CHANNELS = {
    "new_run": "agenthexcore_new_run",
    "run_event": "agenthexcore_run_event",
    "dag_session_event": "agenthexcore_dag_session_event",
    "ingest_queue": "agenthexcore_ingest_queue",
}
