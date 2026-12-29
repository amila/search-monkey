"""Says which services Unstructured Ingest has, and what each can be told. After an upgrade of it, in the connectors' image:

    python -m search_monkey_connectors.library > src/search_monkey_connectors/library.json

A service that is new there is offered from then on. SERVICES in services.py gives it better words.
"""

import json
import sys
import typing

# Rows of databases are not documents yet, and the files of this machine are nobody's business.
NOT_OFFERED = {"astradb", "couchbase", "elasticsearch", "kafka-cloud", "kafka-local", "local", "mongodb", "opensearch", "postgres", "singlestore",
               "snowflake", "sqlite", "teradata", "vastdb",
               "databricks_volumes_aws", "databricks_volumes_azure", "databricks_volumes_gcp"}  # the same as databricks_volumes
# The library sets these by itself, or they lead to files and keys of the machine that it runs on.
NOT_ASKED = {"access_config", "connector_type", "supported_protocols", "protocol", "path_without_protocol", "sample_n_files", "download_dir",
             "ambient_credentials", "look_for_keys", "allow_agent", "private_key_path", "service_account_key_path", "profile"}


def _type(schema: dict) -> str:
    if "type" in schema:
        return schema["type"]
    return next((_type(one) for one in schema.get("anyOf", ()) if one.get("type") != "null"), "string")


def _access(entry):
    """The model of what is secret, which is inside a Secret[...] and may be optional."""
    found = entry.connection_config.model_fields["access_config"].annotation
    while not hasattr(found, "model_fields") or getattr(found, "__pydantic_generic_metadata__", {}).get("args"):
        inner = typing.get_args(found) or found.__pydantic_generic_metadata__["args"]
        found = next(one for one in inner if one is not type(None))
    return found


def models(entry) -> dict:
    return {"access": _access(entry), "connection": entry.connection_config, "index": entry.indexer_config, "download": entry.downloader_config}


def described() -> dict:
    import unstructured_ingest.processes.connectors  # noqa: F401  fills the registry
    from unstructured_ingest.processes.connector_registry import source_registry

    found = {}
    for kind, entry in sorted(source_registry.items()):
        if kind in NOT_OFFERED:
            continue
        fields = []
        for place, model in models(entry).items():
            schema = model.model_json_schema()["properties"] if model else {}
            for name, field in model.model_fields.items() if model else ():
                if name not in NOT_ASKED:
                    fields.append({"name": field.alias or name, "place": place, "type": _type(schema.get(field.alias or name, {})), "needed": field.is_required(),
                                   "about": " ".join((field.description or "").split())[:200]})
        found[kind] = {"fields": fields}
    return found


if __name__ == "__main__":
    json.dump(described(), sys.stdout, indent=1)
    print()
