AGENTMESH_SCHEMA = "agentmesh"
PRODUCT_A_SCHEMA = "product_a"

ALL_SCHEMAS = [AGENTMESH_SCHEMA, PRODUCT_A_SCHEMA]

PG_NOTIFY_CHANNELS = {
    "new_run": "agentmesh_new_run",
    "run_event": "agentmesh_run_event",
    "dag_session_event": "agentmesh_dag_session_event",
    "ingest_queue": "agentmesh_ingest_queue",
}
