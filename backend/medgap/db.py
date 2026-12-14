import logging
from neo4j import GraphDatabase
from pymongo import MongoClient
from redis import Redis
from .config import settings

log = logging.getLogger("medgap.db")
mongo_client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=2500, connectTimeoutMS=2500)
mongo = mongo_client.get_database("medgap")
redis_client = Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
graph_driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password), connection_timeout=3)


def initialize_mongo():
    existing = set(mongo.list_collection_names())
    for name in ("medicines", "pharmacies", "suppliers", "inventory", "deliveries", "predictions", "alerts", "users", "password_resets", "email_verifications"):
        if name not in existing:
            mongo.create_collection(name)
    if "sales_events" not in existing:
        mongo.create_collection("sales_events", timeseries={"timeField": "date", "metaField": "pharmacy_id", "granularity": "days"})
    mongo.users.create_index("email", unique=True)
    mongo.password_resets.create_index("expires_at", expireAfterSeconds=0)
    mongo.email_verifications.create_index("expires_at", expireAfterSeconds=0)
    mongo.inventory.create_index([("pharmacy_id", 1), ("medicine_id", 1)], unique=True)
    mongo.sales_events.create_index([("medicine_id", 1), ("date", -1)])
    mongo.alerts.create_index([("created_at", -1)])


def clear_synthetic_data():
    """Remove records from the old preloaded demo while retaining user accounts."""
    collections = ("medicines", "pharmacies", "suppliers", "inventory", "deliveries", "predictions", "alerts", "users")
    demo_filter = {"$or": [{"synthetic": True}, {"sample_data": True}, {"data_source": "synthetic"}]}
    removed = 0
    for name in collections:
        removed += mongo[name].delete_many(demo_filter).deleted_count
    removed += mongo.users.delete_many({"email": "demo@medgap.local"}).deleted_count
    # MongoDB time-series collections cannot delete by an arbitrary field. The old
    # collection contained only generated history, so replace it when found.
    if mongo.sales_events.find_one(demo_filter, {"_id": 1}):
        mongo.sales_events.drop()
        mongo.create_collection("sales_events", timeseries={"timeField": "date", "metaField": "pharmacy_id", "granularity": "days"})
        mongo.sales_events.create_index([("medicine_id", 1), ("date", -1)])
        removed += 1
    if removed:
        log.info("Removed %s preloaded records; the workspace is now empty", removed)
        redis_client.flushdb()
        with graph_driver.session() as session:
            session.run("MATCH (n) WHERE n.synthetic = true OR n.sample_data = true OR n.data_source = 'synthetic' DETACH DELETE n")


def initialize_graph():
    with graph_driver.session() as session:
        session.run("CREATE CONSTRAINT supplier_id IF NOT EXISTS FOR (n:Supplier) REQUIRE n.id IS UNIQUE")
        session.run("CREATE CONSTRAINT medicine_id IF NOT EXISTS FOR (n:Medicine) REQUIRE n.id IS UNIQUE")
        session.run("CREATE CONSTRAINT pharmacy_id IF NOT EXISTS FOR (n:Pharmacy) REQUIRE n.id IS UNIQUE")


def health_status():
    statuses = {}
    try:
        mongo_client.admin.command("ping")
        statuses["mongodb"] = {"status": "connected", "detail": "MongoDB 7 · medgap"}
    except Exception as exc:
        log.warning("MongoDB health check failed: %s", exc)
        statuses["mongodb"] = {"status": "disconnected", "detail": str(exc)[:120]}
    try:
        redis_client.ping()
        statuses["redis"] = {"status": "connected", "detail": f"Redis {redis_client.info('server').get('redis_version', '7')} · real-time"}
    except Exception as exc:
        log.warning("Redis health check failed: %s", exc)
        statuses["redis"] = {"status": "disconnected", "detail": str(exc)[:120]}
    try:
        graph_driver.verify_connectivity()
        statuses["neo4j"] = {"status": "connected", "detail": "Neo4j 5 · supply graph"}
    except Exception as exc:
        log.warning("Neo4j health check failed: %s", exc)
        statuses["neo4j"] = {"status": "disconnected", "detail": str(exc)[:120]}
    return statuses
