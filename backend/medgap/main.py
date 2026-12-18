import logging
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field

from .auth import (current_user, public_user, router as auth_router,
                   send_link, digest)
from .config import settings
from .db import graph_driver, health_status, initialize_graph, initialize_mongo, mongo, redis_client, clear_synthetic_data

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("medgap")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Compose health dependencies gate startup; retry briefly for cold-start variance.
    for attempt in range(8):
        try:
            initialize_mongo()
            clear_synthetic_data()
            redis_client.ping()
            initialize_graph()
            sync_inventory_cache()
            break
        except Exception:
            if attempt == 7:
                log.exception("Database initialization failed; API will still start so health diagnostics remain available")
            else:
                log.warning("Waiting for databases (%s/8)", attempt + 1)
                time.sleep(2)
    yield


app = FastAPI(title="MedGap API", description="Medicine supply gap intelligence · Gaps Found Early.", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_url, "https://localhost", "http://localhost", "capacitor://localhost", "http://localhost:5173", "http://127.0.0.1:5173"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(auth_router)


def encode(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): encode(v) for k, v in value.items() if k not in ("password_hash", "token_hash")}
    if isinstance(value, list):
        return [encode(v) for v in value]
    return value


def _median(values):
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def sync_low_stock_alert(pharmacy_id, medicine_id, quantity, reorder_level, med_name=None, pharm_name=None, reopen=True):
    alert_id = f"ALT-LOW-{pharmacy_id}-{medicine_id}"
    now = datetime.now(timezone.utc)
    med = None
    if not reorder_level or not med_name:
        med = mongo.medicines.find_one({"_id": medicine_id}, {"name": 1, "reorder_level": 1}) or {}
    if not reorder_level:
        reorder_level = int(med.get("reorder_level", 0))
    existing = mongo.alerts.find_one({"_id": alert_id}, {"status": 1})
    if quantity <= reorder_level and (reorder_level > 0 or quantity == 0):
        if existing and not reopen:
            return None
        if not med_name:
            med_name = (med or {}).get("name", medicine_id)
        if not pharm_name:
            pharm = mongo.pharmacies.find_one({"_id": pharmacy_id}, {"name": 1}) or {}
            pharm_name = pharm.get("name", pharmacy_id)
        severity = "high" if quantity == 0 else "medium"
        title = f"Out of stock: {med_name}" if quantity == 0 else f"Low stock: {med_name}"
        message = f"{pharm_name} has {quantity} units on hand (reorder level {reorder_level})."
        doc = {"type": "low_stock", "severity": severity, "title": title, "medicine_id": medicine_id,
               "medicine_name": med_name, "pharmacy_id": pharmacy_id, "message": message}
        if existing:
            mongo.alerts.update_one({"_id": alert_id}, {"$set": {**doc, "status": "open", "created_at": now, "updated_at": now}})
        else:
            mongo.alerts.update_one(
                {"_id": alert_id},
                {"$setOnInsert": {"_id": alert_id, **doc, "created_at": now, "status": "open"}},
                upsert=True,
            )
        return {"id": alert_id, "title": title, "severity": severity, "message": message}
    elif existing and existing.get("status") != "resolved":
        mongo.alerts.update_one({"_id": alert_id}, {"$set": {"status": "resolved", "updated_at": now}})
    return None


def sync_delivery_alert(delivery_id, supplier_id, status, delay_days, supplier_name=None, created_at=None):
    if status != "delayed":
        return None
    alert_id = f"ALT-DEL-{delivery_id}"
    if not supplier_name:
        sup = mongo.suppliers.find_one({"_id": supplier_id}, {"name": 1}) or {}
        supplier_name = sup.get("name", supplier_id)
    severity = "high" if delay_days >= 4 else "medium"
    title = f"Delayed delivery: {supplier_name}"
    message = f"Delivery from {supplier_name} was delayed by {delay_days} day(s)."
    mongo.alerts.update_one(
        {"_id": alert_id},
        {"$setOnInsert": {
            "_id": alert_id, "type": "delivery_delay", "severity": severity,
            "title": title, "medicine_id": supplier_id,
            "medicine_name": supplier_name, "message": message,
            "created_at": created_at or datetime.now(timezone.utc), "status": "open",
        }},
        upsert=True,
    )
    return {"id": alert_id, "title": title, "severity": severity, "message": message}


def ensure_workspace_alerts(rows=None):
    try:
        rows = rows if rows is not None else stock_rows()
        for row in rows:
            sync_low_stock_alert(row["pharmacy_id"], row["medicine_id"], row["quantity"], row["reorder_level"],
                                 med_name=row["medicine"], pharm_name=row["pharmacy"], reopen=False)
    except Exception:
        log.exception("Failed syncing low-stock alerts")
    try:
        suppliers_map = {s["_id"]: s.get("name", s["_id"]) for s in mongo.suppliers.find({}, {"name": 1})}
        for d in mongo.deliveries.find({"status": "delayed"}):
            sync_delivery_alert(d["_id"], d["supplier_id"], d["status"], d.get("delay_days", 0),
                                supplier_name=suppliers_map.get(d["supplier_id"]), created_at=d.get("created_at"))
    except Exception:
        log.exception("Failed syncing delivery alerts")
    # Backfill demand spike alerts from existing sales_events history regardless of insertion order.
    try:
        meds_map = {m["_id"]: m.get("name", m["_id"]) for m in mongo.medicines.find({}, {"name": 1})}
        pharms_map = {p["_id"]: p.get("name", p["_id"]) for p in mongo.pharmacies.find({}, {"name": 1})}
        daily_docs = list(mongo.sales_events.aggregate([
            {"$group": {"_id": {"pharmacy_id": "$pharmacy_id", "medicine_id": "$medicine_id",
                                "day": {"$dateToString": {"format": "%Y-%m-%d", "date": "$date"}}},
                        "demand": {"$sum": "$quantity_sold"}}},
            {"$sort": {"_id.day": 1}},
        ]))
        grouped = {}
        for row in daily_docs:
            key = (row["_id"]["pharmacy_id"], row["_id"]["medicine_id"])
            grouped.setdefault(key, []).append((row["_id"]["day"], row["demand"]))
        for (pid, mid), series in grouped.items():
            for idx, (day_str, qty) in enumerate(series):
                if idx < 1:
                    continue
                prev = [q for _, q in series[max(0, idx - 30):idx]]
                baseline = min(sum(prev) / len(prev), _median(prev))
                if baseline > 0 and qty > baseline * 1.8 and qty - baseline > 5:
                    alert_id = f"ALT-SPK-{pid}-{mid}-{day_str}"
                    med_name = meds_map.get(mid, mid)
                    pharm_name = pharms_map.get(pid, pid)
                    mongo.alerts.update_one(
                        {"_id": alert_id},
                        {"$setOnInsert": {
                            "_id": alert_id, "type": "demand_spike", "severity": "high",
                            "title": f"Unusual demand for {med_name}", "medicine_id": mid, "medicine_name": med_name,
                            "message": f"{qty} units were recorded at {pharm_name} on {day_str}, above the recent daily baseline of {baseline:.1f}.",
                            "created_at": datetime.now(timezone.utc), "status": "open", "pharmacy_id": pid,
                        }},
                        upsert=True,
                    )
    except Exception:
        log.exception("Failed syncing demand spike alerts")


def stock_rows():
    meds = {m["_id"]: m for m in mongo.medicines.find({}, {"name": 1, "reorder_level": 1, "category": 1, "supplier_ids": 1})}
    pharmacies = {p["_id"]: p for p in mongo.pharmacies.find({}, {"name": 1, "city": 1, "type": 1})}
    records = list(mongo.inventory.find({}))
    pipe = redis_client.pipeline(transaction=False)
    for item in records:
        pipe.hgetall(f"stock:{item['pharmacy_id']}:{item['medicine_id']}")
    live = pipe.execute()
    result = []
    for item, cached in zip(records, live):
        med, pharmacy = meds.get(item["medicine_id"], {}), pharmacies.get(item["pharmacy_id"], {})
        result.append({"id": item["_id"], "pharmacy_id": item["pharmacy_id"], "pharmacy": pharmacy.get("name", item["pharmacy_id"]),
                       "city": pharmacy.get("city", "—"), "site_type": pharmacy.get("type", "pharmacy"),
                       "medicine_id": item["medicine_id"], "medicine": med.get("name", item["medicine_id"]),
                       "category": med.get("category", "General"), "quantity": int(cached.get("quantity", item.get("quantity", 0))),
                       "reorder_level": int(cached.get("reorder_level", item.get("reorder_level", 0))),
                       "supplier_ids": med.get("supplier_ids", [])})
    return result


def sync_inventory_cache():
    """Rebuild only missing live stock keys from persisted inventory records."""
    for item in mongo.inventory.find({}):
        key = f"stock:{item['pharmacy_id']}:{item['medicine_id']}"
        if not redis_client.exists(key):
            redis_client.hset(key, mapping={"quantity": item.get("quantity", 0), "reorder_level": item.get("reorder_level", 0)})
        if int(item.get("quantity", 0)) > 0:
            redis_client.sadd(f"avail:{item['medicine_id']}", item["pharmacy_id"])


def demand_by_site(days=30):
    start = datetime.now(timezone.utc) - timedelta(days=days)
    pipeline = [{"$match": {"date": {"$gte": start}}},
                {"$group": {"_id": {"medicine_id": "$medicine_id", "pharmacy_id": "$pharmacy_id"}, "total": {"$sum": "$quantity_sold"}}}]
    return {(x["_id"]["pharmacy_id"], x["_id"]["medicine_id"]): x["total"] / days for x in mongo.sales_events.aggregate(pipeline)}


def recommendations(limit=100):
    rows = stock_rows()
    daily = demand_by_site(30)
    output = []
    for row in rows:
        demand = daily.get((row["pharmacy_id"], row["medicine_id"]), 0)
        days_left = row["quantity"] / demand if demand > 0 else None
        if row["quantity"] <= row["reorder_level"] or (days_left is not None and days_left <= 14):
            # A 21-day target protects a site through one replenishment cycle.
            target = max(row["reorder_level"], int(demand * 21))
            days_score = 30 if days_left is None else min(days_left, 30)
            score = min(100, max(0, int((1 - days_score / 30) * 75 + (20 if row["quantity"] <= row["reorder_level"] else 0))))
            output.append({**row, "days_until_stockout": round(days_left, 1) if days_left is not None else None, "daily_demand": round(demand, 1),
                           "order_quantity": max(0, target - row["quantity"]), "risk_score": score,
                           "risk_level": "Critical" if days_left is not None and days_left <= 4 else "High" if score >= 65 else "Medium",
                           "reason": "Below reorder point" if row["quantity"] <= row["reorder_level"] else "Forecast demand may exceed available stock"})
    output.sort(key=lambda x: (x["risk_score"], -x["order_quantity"]), reverse=True)
    return output[:limit]


class StockEvent(BaseModel):
    pharmacy_id: str
    medicine_id: str
    delta: int = Field(ge=-100000, le=100000)
    reason: str = Field(default="Manual stock adjustment", max_length=160)


class MedicineCreate(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    category: str = Field(default="General", min_length=2, max_length=80)
    unit: str = Field(default="packs", min_length=1, max_length=40)
    reorder_level: int = Field(default=0, ge=0, le=100000000)
    supplier_ids: list[str] = Field(default_factory=list)


class PharmacyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    type: str = Field(default="pharmacy", pattern="^(pharmacy|hospital)$")
    city: str = Field(min_length=2, max_length=100)


class SupplierCreate(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    region: str = Field(default="Unspecified", max_length=100)


class InventoryCreate(BaseModel):
    pharmacy_id: str
    medicine_id: str
    quantity: int = Field(ge=0, le=100000000)
    reorder_level: int = Field(ge=0, le=100000000)


class SalesEventCreate(BaseModel):
    medicine_id: str
    pharmacy_id: str
    quantity_sold: int = Field(ge=0, le=10000000)
    date: datetime


class DeliveryCreate(BaseModel):
    supplier_id: str
    status: str = Field(pattern="^(delivered|delayed)$")
    delay_days: int = Field(default=0, ge=0, le=3650)


class ProfileUpdate(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: Optional[EmailStr] = None


class AlertUpdate(BaseModel):
    status: str = Field(pattern="^(open|acknowledged|resolved)$")


class PreferenceUpdate(BaseModel):
    low_stock_alerts: bool = True
    demand_anomaly_alerts: bool = True
    weekly_digest: bool = False
    timezone: str = "Asia/Kolkata"


@app.get("/api/health/live")
def live():
    return {"status": "ok", "service": "medgap-api"}


@app.get("/api/health")
def health(user=Depends(current_user)):
    statuses = health_status()
    return {"databases": statuses, "overall": "connected" if all(x["status"] == "connected" for x in statuses.values()) else "degraded", "checked_at": datetime.now(timezone.utc).isoformat()}


@app.get("/api/setup")
def workspace_setup(user=Depends(current_user)):
    medicines = list(mongo.medicines.find({}, {"_id": 1, "name": 1, "category": 1, "unit": 1, "reorder_level": 1, "supplier_ids": 1}).sort("name", 1))
    pharmacies = list(mongo.pharmacies.find({}, {"_id": 1, "name": 1, "type": 1, "city": 1}).sort("name", 1))
    suppliers = list(mongo.suppliers.find({}, {"_id": 1, "name": 1, "region": 1}).sort("name", 1))
    return {"medicines": [{"id": x.pop("_id"), **x} for x in medicines],
            "pharmacies": [{"id": x.pop("_id"), **x} for x in pharmacies],
            "suppliers": [{"id": x.pop("_id"), **x} for x in suppliers],
            "counts": {"medicines": len(medicines), "pharmacies": len(pharmacies), "suppliers": len(suppliers), "inventory": mongo.inventory.count_documents({}), "sales_events": mongo.sales_events.count_documents({})}}


@app.post("/api/medicines", status_code=201)
def create_medicine(body: MedicineCreate, user=Depends(current_user)):
    supplier_ids = list(dict.fromkeys(body.supplier_ids))
    if supplier_ids and mongo.suppliers.count_documents({"_id": {"$in": supplier_ids}}) != len(supplier_ids):
        raise HTTPException(400, "Choose suppliers that exist in this workspace")
    medicine_id = f"MED-{secrets.token_hex(5).upper()}"
    document = {"_id": medicine_id, **body.model_dump(exclude={"supplier_ids"}), "supplier_ids": supplier_ids, "created_at": datetime.now(timezone.utc)}
    mongo.medicines.insert_one(document)
    with graph_driver.session() as session:
        session.run("MERGE (m:Medicine {id:$id}) SET m.name=$name", id=medicine_id, name=body.name)
        if supplier_ids:
            session.run("UNWIND $ids AS supplier_id MATCH (s:Supplier {id:supplier_id}), (m:Medicine {id:$medicine_id}) MERGE (s)-[:SUPPLIES]->(m)", ids=supplier_ids, medicine_id=medicine_id)
    return {"id": medicine_id, "name": body.name}


@app.post("/api/pharmacies", status_code=201)
def create_pharmacy(body: PharmacyCreate, user=Depends(current_user)):
    pharmacy_id = f"PH-{secrets.token_hex(5).upper()}"
    document = {"_id": pharmacy_id, **body.model_dump(), "created_at": datetime.now(timezone.utc)}
    mongo.pharmacies.insert_one(document)
    with graph_driver.session() as session:
        session.run("MERGE (p:Pharmacy {id:$id}) SET p.name=$name", id=pharmacy_id, name=body.name)
    return {"id": pharmacy_id, "name": body.name}


@app.post("/api/suppliers", status_code=201)
def create_supplier(body: SupplierCreate, user=Depends(current_user)):
    supplier_id = f"SUP-{secrets.token_hex(5).upper()}"
    values = body.model_dump()
    values["region"] = values["region"].strip() or "Unspecified"
    document = {"_id": supplier_id, **values, "created_at": datetime.now(timezone.utc)}
    mongo.suppliers.insert_one(document)
    with graph_driver.session() as session:
        session.run("MERGE (s:Supplier {id:$id}) SET s.name=$name", id=supplier_id, name=body.name)
    return {"id": supplier_id, "name": body.name}


@app.post("/api/inventory", status_code=201)
def create_inventory(body: InventoryCreate, user=Depends(current_user)):
    medicine = mongo.medicines.find_one({"_id": body.medicine_id})
    pharmacy = mongo.pharmacies.find_one({"_id": body.pharmacy_id})
    if not medicine or not pharmacy:
        raise HTTPException(404, "Choose a medicine and location that exist in this workspace")
    now = datetime.now(timezone.utc)
    key = f"stock:{body.pharmacy_id}:{body.medicine_id}"
    existing = mongo.inventory.find_one({"pharmacy_id": body.pharmacy_id, "medicine_id": body.medicine_id})
    if existing:
        if not redis_client.exists(key):
            redis_client.hset(key, mapping={"quantity": existing.get("quantity", 0), "reorder_level": existing.get("reorder_level", 0)})
        quantity = int(redis_client.hincrby(key, "quantity", body.quantity))
        if quantity < 0:
            quantity = 0
            redis_client.hset(key, "quantity", quantity)
        reorder_level = body.reorder_level if body.reorder_level > 0 else int(existing.get("reorder_level", 0))
        redis_client.hset(key, mapping={"reorder_level": reorder_level, "updated_at": now.isoformat()})
        redis_client.xadd("stock_events", {"pharmacy_id": body.pharmacy_id, "medicine_id": body.medicine_id, "delta": body.quantity,
                                           "quantity": quantity, "reason": "Restocked from Workspace setup", "actor": user["email"], "at": now.isoformat()}, maxlen=5000, approximate=True)
        redis_client.publish("alerts", f"stock|{body.pharmacy_id}|{body.medicine_id}|{quantity}")
        if quantity > 0:
            redis_client.sadd(f"avail:{body.medicine_id}", body.pharmacy_id)
        else:
            redis_client.srem(f"avail:{body.medicine_id}", body.pharmacy_id)
        risk = min(100, max(0, int((1 - quantity / max(reorder_level, 1)) * 70 + 20)))
        redis_client.zadd("risk:ranking", {f"{body.pharmacy_id}|{body.medicine_id}": risk})
        mongo.inventory.update_one({"_id": existing["_id"]}, {"$set": {"quantity": quantity, "reorder_level": reorder_level, "updated_at": now}})
        with graph_driver.session() as session:
            session.run("MATCH (m:Medicine {id:$mid}), (p:Pharmacy {id:$pid}) MERGE (m)-[r:STOCKS]->(p) SET r.quantity=$quantity", mid=body.medicine_id, pid=body.pharmacy_id, quantity=quantity)
        triggered = sync_low_stock_alert(body.pharmacy_id, body.medicine_id, quantity, reorder_level, med_name=medicine.get("name"), pharm_name=pharmacy.get("name"))
        return {"id": existing["_id"], "quantity": quantity, "updated": True, "alert": triggered}
    inventory_id = f"INV-{body.pharmacy_id}-{body.medicine_id}"
    document = {"_id": inventory_id, **body.model_dump(), "updated_at": now}
    mongo.inventory.insert_one(document)
    redis_client.hset(key, mapping={"quantity": body.quantity, "reorder_level": body.reorder_level, "updated_at": now.isoformat()})
    if body.quantity > 0:
        redis_client.sadd(f"avail:{body.medicine_id}", body.pharmacy_id)
    else:
        redis_client.srem(f"avail:{body.medicine_id}", body.pharmacy_id)
    risk = max(0, 100 - min(100, body.quantity / max(body.reorder_level, 1) * 55))
    redis_client.zadd("risk:ranking", {f"{body.pharmacy_id}|{body.medicine_id}": risk})
    with graph_driver.session() as session:
        session.run("MATCH (m:Medicine {id:$mid}), (p:Pharmacy {id:$pid}) MERGE (m)-[r:STOCKS]->(p) SET r.quantity=$quantity", mid=body.medicine_id, pid=body.pharmacy_id, quantity=body.quantity)
    triggered = sync_low_stock_alert(body.pharmacy_id, body.medicine_id, body.quantity, body.reorder_level, med_name=medicine.get("name"), pharm_name=pharmacy.get("name"))
    return {"id": inventory_id, "quantity": body.quantity, "alert": triggered}


@app.post("/api/sales-events", status_code=201)
def create_sales_event(body: SalesEventCreate, user=Depends(current_user)):
    medicine = mongo.medicines.find_one({"_id": body.medicine_id})
    pharmacy = mongo.pharmacies.find_one({"_id": body.pharmacy_id})
    if not medicine or not pharmacy:
        raise HTTPException(404, "Choose a medicine and location that exist in this workspace")
    event_date = body.date.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    mongo.sales_events.insert_one({**body.model_dump(), "date": event_date, "created_at": now})
    day_str = event_date.date().isoformat()
    start = event_date - timedelta(days=30)
    daily_rows = list(mongo.sales_events.aggregate([
        {"$match": {"medicine_id": body.medicine_id, "pharmacy_id": body.pharmacy_id, "date": {"$gte": start}}},
        {"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$date"}}, "demand": {"$sum": "$quantity_sold"}}},
        {"$sort": {"_id": 1}},
    ]))
    previous_days = [row["demand"] for row in daily_rows if row["_id"] < day_str]
    if not previous_days:
        earlier_same_day = list(mongo.sales_events.find(
            {"medicine_id": body.medicine_id, "pharmacy_id": body.pharmacy_id, "date": {"$gte": start, "$lt": event_date}},
            {"quantity_sold": 1},
        ))
        previous_days = [int(r.get("quantity_sold", 0)) for r in earlier_same_day if int(r.get("quantity_sold", 0)) > 0]
    day_total = next((row["demand"] for row in daily_rows if row["_id"] == day_str), body.quantity_sold)
    triggered = None
    if previous_days:
        baseline = min(sum(previous_days) / len(previous_days), _median(previous_days))
        check_qty = body.quantity_sold if len(daily_rows) == 1 else max(body.quantity_sold, day_total)
        if baseline > 0 and check_qty > baseline * 1.8 and check_qty - baseline > 5:
            alert_id = f"ALT-SPK-{body.pharmacy_id}-{body.medicine_id}-{day_str}"
            title = f"Unusual demand for {medicine['name']}"
            message = f"{check_qty} units were recorded at {pharmacy['name']} on {day_str}, above the recent daily baseline of {baseline:.1f}."
            mongo.alerts.update_one(
                {"_id": alert_id},
                {"$set": {"type": "demand_spike", "severity": "high", "title": title, "medicine_id": body.medicine_id,
                          "medicine_name": medicine["name"], "message": message, "created_at": now,
                          "status": "open", "pharmacy_id": body.pharmacy_id}},
                upsert=True,
            )
            triggered = {"id": alert_id, "title": title, "severity": "high", "message": message}
    return {"message": "Sales record saved", "alert": triggered}


@app.post("/api/deliveries", status_code=201)
def create_delivery(body: DeliveryCreate, user=Depends(current_user)):
    supplier = mongo.suppliers.find_one({"_id": body.supplier_id})
    if not supplier:
        raise HTTPException(404, "Supplier not found")
    delivery_id = f"DEL-{secrets.token_hex(6).upper()}"
    now = datetime.now(timezone.utc)
    mongo.deliveries.insert_one({"_id": delivery_id, **body.model_dump(), "created_at": now})
    triggered = sync_delivery_alert(delivery_id, body.supplier_id, body.status, body.delay_days, supplier_name=supplier.get("name"), created_at=now)
    return {"id": delivery_id, "alert": triggered}


@app.get("/api/dashboard/summary")
def dashboard_summary(user=Depends(current_user)):
    rows = stock_rows()
    ensure_workspace_alerts(rows)
    alerts = list(mongo.alerts.find({"status": "open"}, {"_id": 1, "type": 1, "severity": 1, "title": 1, "medicine_id": 1, "medicine_name": 1, "message": 1, "created_at": 1}).sort("created_at", -1).limit(5))
    low = [x for x in rows if x["quantity"] <= x["reorder_level"]]
    supplier_risks = supplier_risk_rows()
    delivery_count = mongo.deliveries.count_documents({"status": "delayed"})
    ranked = recommendations(8)
    priority = ranked[0] if ranked else None
    stockout_projection = None
    if priority:
        stockout_projection = {"medicine": priority["medicine"], "pharmacy": priority["pharmacy"],
                               "days_until_stockout": priority["days_until_stockout"],
                               "points": [{"day": day, "on_hand": max(0, round(priority["quantity"] - priority["daily_demand"] * day)),
                                           "reorder_level": priority["reorder_level"]} for day in range(15)]}
    # The chart categories and KPI values are derived from MongoDB records with Redis live quantities.
    first_medicine = mongo.medicines.find_one({}, {"_id": 1, "name": 1}, sort=[("name", 1)])
    return {"metrics": {"medicines": mongo.medicines.count_documents({}), "pharmacies": mongo.pharmacies.count_documents({}),
             "pharmacy_sites": mongo.pharmacies.count_documents({"type": "pharmacy"}), "hospitals": mongo.pharmacies.count_documents({"type": "hospital"}),
             "at_risk": len(low), "anomalies": mongo.alerts.count_documents({"type": "demand_spike", "status": "open"}),
             "delayed_deliveries": delivery_count, "high_risk_suppliers": sum(1 for s in supplier_risks if s["risk_score"] >= 55)},
            "inventory_status": [{"name": "Healthy", "value": sum(1 for x in rows if x["quantity"] > x["reorder_level"] * 1.5), "fill": "#2E9E5B"},
                                 {"name": "Watch", "value": sum(1 for x in rows if x["reorder_level"] < x["quantity"] <= x["reorder_level"] * 1.5), "fill": "#E8A93A"},
                                 {"name": "Low stock", "value": len(low), "fill": "#E46D52"}],
            "demand_medicine": first_medicine.get("name") if first_medicine else None,
            "demand_trend": demand_trend(first_medicine["_id"], 30) if first_medicine else [], "stockout_projection": stockout_projection,
            "risk_ranking": ranked, "recent_alerts": encode(alerts)}


def demand_trend(medicine_id, days=30):
    start = datetime.now(timezone.utc) - timedelta(days=days)
    pipeline = [{"$match": {"medicine_id": medicine_id, "date": {"$gte": start}}},
                {"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$date"}}, "demand": {"$sum": "$quantity_sold"}}},
                {"$sort": {"_id": 1}}]
    rows = list(mongo.sales_events.aggregate(pipeline))
    return [{"date": x["_id"], "demand": x["demand"]} for x in rows]


@app.get("/api/inventory")
def inventory(search: str = "", status: str = "all", user=Depends(current_user)):
    rows = stock_rows()
    if search:
        needle = search.lower()
        rows = [r for r in rows if needle in r["medicine"].lower() or needle in r["pharmacy"].lower() or needle in r["city"].lower()]
    if status == "low":
        rows = [r for r in rows if r["quantity"] <= r["reorder_level"]]
    elif status == "out":
        rows = [r for r in rows if r["quantity"] <= 0]
    elif status == "healthy":
        rows = [r for r in rows if r["quantity"] > r["reorder_level"]]
    return {"total": len(rows), "items": rows}


@app.post("/api/inventory/stock-event")
def create_stock_event(body: StockEvent, user=Depends(current_user)):
    record = mongo.inventory.find_one({"pharmacy_id": body.pharmacy_id, "medicine_id": body.medicine_id})
    if not record:
        raise HTTPException(404, "No inventory record exists for that pharmacy and medicine")
    key = f"stock:{body.pharmacy_id}:{body.medicine_id}"
    if not redis_client.exists(key):
        redis_client.hset(key, mapping={"quantity": record["quantity"], "reorder_level": record["reorder_level"]})
    quantity = int(redis_client.hincrby(key, "quantity", body.delta))
    if quantity < 0:
        quantity = 0
        redis_client.hset(key, "quantity", quantity)
    now = datetime.now(timezone.utc)
    redis_client.hset(key, "updated_at", now.isoformat())
    event_id = redis_client.xadd("stock_events", {"pharmacy_id": body.pharmacy_id, "medicine_id": body.medicine_id, "delta": body.delta,
                                                  "quantity": quantity, "reason": body.reason, "actor": user["email"], "at": now.isoformat()}, maxlen=5000, approximate=True)
    redis_client.publish("alerts", f"stock|{body.pharmacy_id}|{body.medicine_id}|{quantity}")
    if quantity > 0:
        redis_client.sadd(f"avail:{body.medicine_id}", body.pharmacy_id)
    else:
        redis_client.srem(f"avail:{body.medicine_id}", body.pharmacy_id)
    risk = min(100, max(0, int((1 - quantity / max(record["reorder_level"], 1)) * 70 + 20)))
    redis_client.zadd("risk:ranking", {f"{body.pharmacy_id}|{body.medicine_id}": risk})
    mongo.inventory.update_one({"_id": record["_id"]}, {"$set": {"quantity": quantity, "updated_at": now}})
    with graph_driver.session() as session:
        session.run("MATCH (m:Medicine {id:$medicine_id})-[r:STOCKS]->(p:Pharmacy {id:$pharmacy_id}) SET r.quantity=$quantity", pharmacy_id=body.pharmacy_id, medicine_id=body.medicine_id, quantity=quantity)
    triggered = sync_low_stock_alert(body.pharmacy_id, body.medicine_id, quantity, record.get("reorder_level", 0))
    return {"event_id": event_id, "quantity": quantity, "key": key, "updated_at": now.isoformat(), "stream": "stock_events", "alert": triggered}


@app.get("/api/stock-events")
def stock_events(limit: int = Query(20, ge=1, le=100), user=Depends(current_user)):
    events = redis_client.xrevrange("stock_events", count=limit)
    return {"stream": "stock_events", "events": [{"id": event_id, **fields} for event_id, fields in events]}


@app.get("/api/forecast")
def forecast(medicine_id: str = "", pharmacy_id: str = "", user=Depends(current_user)):
    medicine = mongo.medicines.find_one({"_id": medicine_id})
    if not medicine:
        raise HTTPException(404, "Medicine not found")
    start = datetime.now(timezone.utc) - timedelta(days=70)
    sales_site_ids = set(mongo.sales_events.distinct("pharmacy_id", {"medicine_id": medicine_id, "date": {"$gte": start}}))
    inv_site_ids = {r["pharmacy_id"] for r in mongo.inventory.find({"medicine_id": medicine_id}, {"pharmacy_id": 1})}
    site_ids = sales_site_ids | inv_site_ids
    pharm_docs = list(mongo.pharmacies.find({"_id": {"$in": list(site_ids)}} if site_ids else {}, {"_id": 1, "name": 1, "type": 1, "city": 1}).sort("name", 1))
    locations = [{"id": p["_id"], "name": p["name"], "type": p.get("type", "pharmacy"), "city": p.get("city", "—"),
                  "has_sales": p["_id"] in sales_site_ids} for p in pharm_docs]
    selected_site = next((loc for loc in locations if loc["id"] == pharmacy_id), None) if pharmacy_id else None
    if pharmacy_id and not selected_site:
        raise HTTPException(404, "Care location not found for this medicine")

    match = {"medicine_id": medicine_id, "date": {"$gte": start}}
    if selected_site:
        match["pharmacy_id"] = selected_site["id"]
    pipeline = [{"$match": match},
                {"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$date"}}, "demand": {"$sum": "$quantity_sold"}}}, {"$sort": {"_id": 1}}]
    history = [{"date": x["_id"], "demand": int(x["demand"])} for x in mongo.sales_events.aggregate(pipeline)]
    location_label = (f"{selected_site['name']} ({selected_site['type'].title()} · {selected_site['city']})"
                      if selected_site else f"All care locations ({len(locations)} site{'s' if len(locations) != 1 else ''})")
    if not history:
        return {"medicine": medicine["name"], "medicine_id": medicine_id, "pharmacy_id": selected_site["id"] if selected_site else "",
                "pharmacy_name": selected_site["name"] if selected_site else None, "location_label": location_label,
                "locations": locations, "history": [], "forecast": [], "days_until_stockout": None,
                "tightest_location": None, "mape": None, "confidence": "Unavailable", "daily_network_demand": 0,
                "anomalies": [], "no_history": True}
    values = [x["demand"] for x in history]
    training = values[-30:]
    baseline = sum(training) / len(training)
    predictions = []
    tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
    for day in range(14):
        predicted = max(0, round(baseline * (1 + 0.002 * day), 1))
        predictions.append({"date": (tomorrow + timedelta(days=day)).isoformat(), "demand": predicted,
                            "lower": round(predicted * .78, 1), "upper": round(predicted * 1.22, 1)})
    test_actual = values[-14:]
    validation_train = values[-28:-14]
    validation_mean = sum(validation_train) / max(len(validation_train), 1)
    mape = sum(abs(a - validation_mean) / max(a, 1) for a in test_actual) / len(test_actual) * 100 if test_actual else 0
    site_demand = demand_by_site(30)
    site_stock = [x for x in stock_rows() if x["medicine_id"] == medicine_id and (not selected_site or x["pharmacy_id"] == selected_site["id"])]
    days_stockout = None
    tightest_location = None
    if site_stock:
        scored = [(round(x["quantity"] / max(site_demand.get((x["pharmacy_id"], medicine_id), .1), .1), 1), x["pharmacy"]) for x in site_stock]
        days_stockout, tightest_location = min(scored, key=lambda item: item[0])
    anomalies = []
    for idx, item in enumerate(history):
        if idx >= 1:
            previous = [x["demand"] for x in history[max(0, idx - 30):idx]]
            mean = min(sum(previous) / len(previous), _median(previous))
            if mean > 0 and item["demand"] > mean * 1.8 and item["demand"] - mean > 5:
                anomalies.append({**item, "baseline": round(mean, 1), "multiple": round(item["demand"] / max(mean, .1), 1)})
    return {"medicine": medicine["name"], "medicine_id": medicine_id, "pharmacy_id": selected_site["id"] if selected_site else "",
            "pharmacy_name": selected_site["name"] if selected_site else None, "location_label": location_label,
            "locations": locations, "history": history[-42:], "forecast": predictions,
            "days_until_stockout": days_stockout, "tightest_location": tightest_location,
            "mape": round(min(mape, 999), 1), "confidence": "78–122%",
            "daily_network_demand": round(baseline, 1), "anomalies": anomalies[-8:]}


@app.get("/api/anomalies")
def anomalies(user=Depends(current_user)):
    alerts = list(mongo.alerts.find({"type": "demand_spike"}, {"_id": 1, "medicine_id": 1, "medicine_name": 1, "title": 1, "message": 1, "severity": 1, "created_at": 1, "status": 1}).sort("created_at", -1))
    return {"items": encode(alerts)}


def supplier_risk_rows():
    output = []
    for supplier in mongo.suppliers.find({}):
        deliveries = list(mongo.deliveries.find({"supplier_id": supplier["_id"]}, {"status": 1, "delay_days": 1}))
        delayed = sum(1 for d in deliveries if d.get("status") == "delayed")
        on_time_rate = round((len(deliveries) - delayed) / len(deliveries) * 100) if deliveries else 0
        avg_delay = round(sum(d.get("delay_days", 0) for d in deliveries) / max(len(deliveries), 1), 1)
        score = min(99, max(1, round((100 - on_time_rate) * .68 + avg_delay * 6))) if deliveries else 0
        meds = mongo.medicines.count_documents({"supplier_ids": supplier["_id"]})
        output.append({"id": supplier["_id"], "name": supplier["name"], "region": supplier.get("region", "—"), "risk_score": score,
                       "risk_level": "High" if score >= 55 else "Medium" if score >= 30 else "Low" if deliveries else "Unknown", "on_time_rate": on_time_rate,
                       "avg_delay_days": avg_delay, "delayed_deliveries": delayed, "deliveries": len(deliveries), "medicines": meds})
    return sorted(output, key=lambda x: x["risk_score"], reverse=True)


@app.get("/api/suppliers")
def suppliers(user=Depends(current_user)):
    return {"items": supplier_risk_rows()}


@app.get("/api/suppliers/{supplier_id}/impact")
def supplier_impact(supplier_id: str, user=Depends(current_user)):
    try:
        supplier = mongo.suppliers.find_one({"_id": supplier_id})
        if not supplier:
            raise HTTPException(404, "Supplier not found")
        with graph_driver.session() as session:
            session.run("MERGE (s:Supplier {id:$id}) SET s.name=$name", id=supplier_id, name=supplier["name"]).consume()
            record = session.run("MATCH (s:Supplier {id:$id}) OPTIONAL MATCH (s)-[:SUPPLIES]->(m:Medicine) OPTIONAL MATCH (m)-[:STOCKS]->(p:Pharmacy) WITH s,m,collect(DISTINCT p) AS ps RETURN s.name AS supplier,collect(DISTINCT CASE WHEN m IS NULL THEN null ELSE {id:m.id,name:m.name,single_source: size([(other:Supplier)-[:SUPPLIES]->(m) | other.id]) = 1, pharmacies:[p IN ps WHERE p IS NOT NULL | {id:p.id,name:p.name}]} END) AS linked", id=supplier_id).single()
        medicines = [item for item in (record["linked"] or []) if item]
        pharmacies = {p["id"]: p["name"] for m in medicines for p in m["pharmacies"]}
        single_count = sum(1 for m in medicines if m["single_source"])
        actions = (["Link medicines to this supplier in Workspace setup to map its impact."] if not medicines else []) + (["Identify a secondary source for single-source medicines."] if single_count else []) + (["Increase safety stock at affected sites before switching suppliers.", "Confirm lead times with alternate regional suppliers."] if medicines else [])
        return {"supplier": record["supplier"], "supplier_id": supplier_id, "medicines": medicines, "affected_pharmacies": list(pharmacies.values()),
                "single_source_count": single_count, "recommended_actions": actions}
    except HTTPException:
        raise
    except Exception as exc:
        log.exception("Neo4j supplier impact failed")
        raise HTTPException(503, f"Supplier graph is unavailable: {str(exc)[:100]}")


@app.get("/api/network")
def supplier_network(user=Depends(current_user)):
    try:
        with graph_driver.session() as session:
            nodes = session.run("MATCH (n) WHERE n:Supplier OR n:Medicine OR n:Pharmacy RETURN n.id AS id,n.name AS label,CASE WHEN n:Supplier THEN 'Supplier' WHEN n:Medicine THEN 'Medicine' ELSE 'Pharmacy' END AS type ORDER BY type,label").data()
            edges = session.run("MATCH (a)-[r]->(b) WHERE type(r) IN ['SUPPLIES','STOCKS','ORDERS_FROM'] RETURN a.id AS source,b.id AS target,type(r) AS type").data()
        return {"nodes": nodes, "edges": edges}
    except Exception as exc:
        raise HTTPException(503, f"Neo4j graph is unavailable: {str(exc)[:100]}")


@app.get("/api/recommendations")
def recommendation_list(limit: int = Query(60, ge=1, le=200), user=Depends(current_user)):
    return {"items": recommendations(limit)}


@app.get("/api/availability")
def availability(search: str = "", user=Depends(current_user)):
    meds = list(mongo.medicines.find({}, {"_id": 1, "name": 1, "category": 1}))
    if search:
        meds = [m for m in meds if search.lower() in m["name"].lower()]
    med_ids = [m["_id"] for m in meds]
    rows = [r for r in stock_rows() if r["medicine_id"] in med_ids]
    return {"medicines": [{"id": m["_id"], "name": m["name"], "category": m.get("category")} for m in meds], "items": rows}


@app.get("/api/alerts")
def alerts(status: str = "all", user=Depends(current_user)):
    ensure_workspace_alerts()
    query = {} if status == "all" else {"status": status}
    items = list(mongo.alerts.find(query).sort("created_at", -1).limit(100))
    return {"items": encode(items)}


@app.patch("/api/alerts/{alert_id}")
def update_alert(alert_id: str, body: AlertUpdate, user=Depends(current_user)):
    result = mongo.alerts.update_one({"_id": alert_id}, {"$set": {"status": body.status, "updated_at": datetime.now(timezone.utc), "updated_by": user["email"]}})
    if result.matched_count == 0:
        raise HTTPException(404, "Alert not found")
    return {"id": alert_id, "status": body.status}


@app.get("/api/database/overview")
def database_overview(user=Depends(current_user)):
    names = ["medicines", "pharmacies", "suppliers", "inventory", "sales_events", "deliveries", "predictions", "alerts", "users", "password_resets"]
    collections = []
    for name in names:
        try:
            count = mongo[name].count_documents({})
            indexes = list(mongo[name].index_information().keys())
            sample = mongo[name].find_one({}, {"password_hash": 0, "token_hash": 0})
            fields = [{"name": key, "type": type(value).__name__} for key, value in (sample or {}).items()]
            if "synthetic" not in [x["name"] for x in fields]:
                fields.append({"name": "synthetic", "type": "bool"})
            collections.append({"name": name, "documents": count, "fields": fields, "indexes": indexes,
                                "sample": encode(sample) if sample else None, "storage": "time-series" if name == "sales_events" else "documents"})
        except Exception as exc:
            collections.append({"name": name, "documents": 0, "fields": [], "indexes": [], "sample": None, "error": str(exc)[:100]})
    try:
        redis_details = redis_overview()
    except Exception as exc:
        redis_details = {"error": str(exc)[:120]}
    try:
        graph_details = graph_overview()
    except Exception as exc:
        graph_details = {"error": str(exc)[:120]}
    return {"databases": health_status(), "mongodb": {"database": "medgap", "collections": collections}, "redis": redis_details, "neo4j": graph_details}


def redis_overview():
    examples = []
    counts = {"stock hashes": 0, "availability sets": 0, "streams": 0, "sorted sets": 0, "other": 0}
    wanted = []
    for pattern in ("stock:*", "avail:*"):
        wanted.extend(list(redis_client.scan_iter(match=pattern, count=100))[:2])
    wanted.extend(["risk:ranking", "stock_events"])
    for key in redis_client.scan_iter(count=100):
        typ = redis_client.type(key)
        if key.startswith("stock:"):
            counts["stock hashes"] += 1
        elif key.startswith("avail:"):
            counts["availability sets"] += 1
        elif typ == "stream":
            counts["streams"] += 1
        elif typ == "zset":
            counts["sorted sets"] += 1
        else:
            counts["other"] += 1
        if key in wanted and len(examples) < 18:
            if typ == "hash":
                value = redis_client.hgetall(key)
            elif typ == "set":
                value = sorted(redis_client.smembers(key))[:12]
            elif typ == "zset":
                value = redis_client.zrevrange(key, 0, 7, withscores=True)
            elif typ == "stream":
                value = [{"id": i, **v} for i, v in redis_client.xrevrange(key, count=3)]
            else:
                value = "Available to subscribed consumers"
            examples.append({"key": key, "type": typ, "value": value})
    try:
        groups = redis_client.xinfo_groups("stock_events")
    except Exception:
        groups = []
    return {"version": redis_client.info("server").get("redis_version", "7"), "counts": counts, "examples": examples,
            "consumer_groups": groups, "pubsub_channels": redis_client.pubsub_channels(), "pubsub_channel_examples": ["alerts"]}


def graph_overview():
    with graph_driver.session() as session:
        node_rows = session.run("MATCH (n) RETURN labels(n)[0] AS label,count(*) AS count").data()
        rel_rows = session.run("MATCH ()-[r]->() RETURN type(r) AS type,count(*) AS count").data()
        samples = session.run("MATCH (s:Supplier)-[:SUPPLIES]->(m:Medicine) RETURN s.name AS supplier,m.name AS medicine LIMIT 12").data()
        single = session.run("MATCH (m:Medicine)<-[:SUPPLIES]-(s:Supplier) WITH m,collect(s) AS suppliers WHERE size(suppliers)=1 RETURN m.id AS id,m.name AS name,head(suppliers).name AS supplier LIMIT 20").data()
        network = session.run("MATCH (s:Supplier)-[:SUPPLIES]->(m:Medicine) OPTIONAL MATCH (m)-[:STOCKS]->(p:Pharmacy) RETURN s.id AS sid,s.name AS supplier,m.id AS mid,m.name AS medicine,collect(DISTINCT {id:p.id,name:p.name}) AS pharmacies LIMIT 120").data()
    nodes, edges = {}, []
    for row in network:
        nodes[row["sid"]] = {"id": row["sid"], "label": row["supplier"], "type": "Supplier"}
        nodes[row["mid"]] = {"id": row["mid"], "label": row["medicine"], "type": "Medicine"}
        edges.append({"source": row["sid"], "target": row["mid"], "type": "SUPPLIES"})
        for pharmacy in row["pharmacies"]:
            if pharmacy["id"]:
                nodes[pharmacy["id"]] = {"id": pharmacy["id"], "label": pharmacy["name"], "type": "Pharmacy"}
                if not any(e["source"] == row["mid"] and e["target"] == pharmacy["id"] for e in edges):
                    edges.append({"source": row["mid"], "target": pharmacy["id"], "type": "STOCKS"})
    return {"nodes": node_rows, "relationships": rel_rows, "samples": samples, "single_source": single,
            "network": {"nodes": list(nodes.values()), "edges": edges},
            "queries": [{"label": "Supplier → medicine", "cypher": "MATCH (s:Supplier)-[:SUPPLIES]->(m:Medicine) RETURN s,m LIMIT 50"},
                        {"label": "Single-source medicines", "cypher": "MATCH (m:Medicine)<-[:SUPPLIES]-(s:Supplier) WITH m,collect(s) AS suppliers WHERE size(suppliers)=1 RETURN m,head(suppliers)"}]}


@app.get("/api/database/collections/{collection}")
def collection_records(collection: str, limit: int = Query(10, ge=1, le=30), user=Depends(current_user)):
    allowed = {"medicines", "pharmacies", "suppliers", "inventory", "sales_events", "deliveries", "predictions", "alerts", "users", "password_resets"}
    if collection not in allowed:
        raise HTTPException(404, "Collection not found")
    records = list(mongo[collection].find({}, {"password_hash": 0, "token_hash": 0}).limit(limit))
    return {"collection": collection, "records": encode(records)}


@app.get("/api/database/redis")
def redis_inspection(user=Depends(current_user)):
    return redis_overview()


@app.get("/api/database/graph")
def graph_inspection(user=Depends(current_user)):
    try:
        return graph_overview()
    except Exception as exc:
        raise HTTPException(503, f"Neo4j is unavailable: {str(exc)[:100]}")


@app.get("/api/profile")
def profile(user=Depends(current_user)):
    return public_user(user)


@app.patch("/api/profile")
def update_profile(body: ProfileUpdate, user=Depends(current_user)):
    updates = {"name": body.full_name.strip()}
    mongo.users.update_one({"_id": user["_id"]}, {"$set": updates})
    response = {"profile": {**public_user(user), "full_name": body.full_name.strip()}, "email_change": None}
    if body.email and body.email.lower() != user["email"]:
        new_email = body.email.lower().strip()
        if mongo.users.find_one({"email": new_email}):
            raise HTTPException(409, "That email is already in use")
        import secrets
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        mongo.email_verifications.delete_many({"user_id": str(user["_id"])} )
        mongo.email_verifications.insert_one({"user_id": str(user["_id"]), "new_email": new_email, "token_hash": digest(token), "expires_at": now + timedelta(minutes=30)})
        url = f"{settings.frontend_url}/verify-email?token={token}"
        delivery = "not_configured"
        try:
            delivery = "smtp" if send_link(new_email, "Confirm your MedGap email", url) else "console"
        except Exception:
            log.exception("Email verification delivery failed")
            delivery = "failed"
        response["email_change"] = {"status": "pending", "delivery": delivery}
    return response


@app.post("/api/profile/request-verification")
def request_email_verification(user=Depends(current_user)):
    import secrets
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    mongo.email_verifications.delete_many({"user_id": str(user["_id"])})
    mongo.email_verifications.insert_one({"user_id": str(user["_id"]), "new_email": user["email"], "token_hash": digest(token), "expires_at": now + timedelta(minutes=30)})
    url = f"{settings.frontend_url}/verify-email?token={token}"
    try:
        delivery = "smtp" if send_link(user["email"], "Verify your MedGap email", url) else "console"
    except Exception:
        log.exception("Email verification delivery failed")
        delivery = "failed"
    return {"message": "A verification link has been sent to your email.", "delivery": delivery}


@app.post("/api/profile/verify-email")
def verify_email(token: str, user=Depends(current_user)):
    record = mongo.email_verifications.find_one({"user_id": str(user["_id"]), "token_hash": digest(token), "expires_at": {"$gt": datetime.now(timezone.utc)}})
    if not record:
        raise HTTPException(400, "This verification link is invalid or expired")
    if mongo.users.find_one({"email": record["new_email"]}):
        raise HTTPException(409, "That email is already in use")
    mongo.users.update_one({"_id": user["_id"]}, {"$set": {"email": record["new_email"], "email_verified": True}})
    mongo.email_verifications.delete_many({"user_id": str(user["_id"])} )
    return {"message": "Email updated", "email": record["new_email"]}


@app.get("/api/preferences")
def get_preferences(user=Depends(current_user)):
    return user.get("preferences", {"low_stock_alerts": True, "demand_anomaly_alerts": True, "weekly_digest": False, "timezone": "Asia/Kolkata"})


@app.put("/api/preferences")
def save_preferences(body: PreferenceUpdate, user=Depends(current_user)):
    preferences = body.model_dump()
    mongo.users.update_one({"_id": user["_id"]}, {"$set": {"preferences": preferences}})
    return preferences

