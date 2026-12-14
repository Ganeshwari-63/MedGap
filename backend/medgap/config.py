import os


class Settings:
    mongodb_uri = os.getenv("MONGODB_URI", "mongodb://medgap:medgap_local_change_me@localhost:27017/medgap?authSource=admin")
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    neo4j_uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    neo4j_user = os.getenv("NEO4J_USER", "neo4j")
    neo4j_password = os.getenv("NEO4J_PASSWORD", "medgap_graph_change_me")
    jwt_secret = os.getenv("JWT_SECRET", "replace_this_local_secret_before_deployment_please")
    jwt_expire_minutes = int(os.getenv("JWT_EXPIRE_MINUTES", "720"))
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
    smtp_host = os.getenv("SMTP_HOST", "mailpit")
    smtp_port = int(os.getenv("SMTP_PORT", "1025"))
    smtp_user = os.getenv("SMTP_USER", "")
    smtp_password = os.getenv("SMTP_PASSWORD", "")
    smtp_from = os.getenv("SMTP_FROM", "MedGap <noreply@medgap.local>")
    smtp_starttls = os.getenv("SMTP_STARTTLS", "false").lower() == "true"


settings = Settings()
