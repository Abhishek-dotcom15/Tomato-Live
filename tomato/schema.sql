PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS actors(
  id TEXT PRIMARY KEY, scope TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('customer','restaurant','rider')),
  capacity INTEGER NOT NULL DEFAULT 0, lat REAL NOT NULL, lng REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS actors_scope ON actors(scope,role);

CREATE TABLE IF NOT EXISTS locations(
  pk INTEGER PRIMARY KEY, rider_id TEXT UNIQUE NOT NULL REFERENCES actors(id),
  lat REAL NOT NULL, lng REAL NOT NULL, seen REAL NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS geo USING rtree(pk,min_lat,max_lat,min_lng,max_lng);
CREATE TRIGGER IF NOT EXISTS geo_insert AFTER INSERT ON locations BEGIN
  INSERT INTO geo VALUES(new.pk,new.lat,new.lat,new.lng,new.lng);
END;
CREATE TRIGGER IF NOT EXISTS geo_update AFTER UPDATE OF lat,lng ON locations BEGIN
  UPDATE geo SET min_lat=new.lat,max_lat=new.lat,min_lng=new.lng,max_lng=new.lng WHERE pk=new.pk;
END;
CREATE TRIGGER IF NOT EXISTS geo_delete AFTER DELETE ON locations BEGIN
  DELETE FROM geo WHERE pk=old.pk;
END;

CREATE TABLE IF NOT EXISTS orders(
  id TEXT PRIMARY KEY, scope TEXT NOT NULL,
  customer_id TEXT NOT NULL REFERENCES actors(id), restaurant_id TEXT NOT NULL REFERENCES actors(id),
  total INTEGER NOT NULL CHECK(total>0), items TEXT NOT NULL,
  lat REAL NOT NULL, lng REAL NOT NULL, created REAL NOT NULL, stage_since REAL NOT NULL,
  promised_at REAL NOT NULL, status TEXT NOT NULL CHECK(status IN
    ('PLACED','ACCEPTED','READY','PICKED_UP','DELIVERED','CANCELLED')),
  paid INTEGER NOT NULL DEFAULT 0 CHECK(paid IN (0,1)), rider_id TEXT REFERENCES actors(id),
  route_id TEXT, stop_no INTEGER, no_rider INTEGER NOT NULL DEFAULT 0, surge INTEGER NOT NULL DEFAULT 0,
  idem TEXT NOT NULL, fingerprint TEXT NOT NULL, UNIQUE(customer_id,idem),
  CHECK(paid=1 OR status IN ('PLACED','CANCELLED')),
  CHECK(rider_id IS NOT NULL OR status NOT IN ('PICKED_UP','DELIVERED'))
);
CREATE INDEX IF NOT EXISTS ready_idx ON orders(scope,restaurant_id,status);
CREATE INDEX IF NOT EXISTS rider_idx ON orders(rider_id,status);
CREATE INDEX IF NOT EXISTS route_idx ON orders(route_id,status);

CREATE TABLE IF NOT EXISTS payments(
  id TEXT PRIMARY KEY, order_id TEXT UNIQUE NOT NULL REFERENCES orders(id),
  amount INTEGER NOT NULL, received REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS offers(
  id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
  rider_id TEXT NOT NULL REFERENCES actors(id), issued REAL NOT NULL, expires REAL NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('PENDING','ACCEPTED','EXPIRED','CANCELLED')),
  surge INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON offers(order_id) WHERE status='PENDING';
CREATE INDEX IF NOT EXISTS incoming_idx ON offers(rider_id,status,expires);
CREATE INDEX IF NOT EXISTS offer_history ON offers(order_id,status,rider_id);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('dispatch','expire')),
  order_id TEXT NOT NULL REFERENCES orders(id), offer_id TEXT REFERENCES offers(id), due REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS dispatch_idx ON jobs(order_id) WHERE kind='dispatch';
CREATE UNIQUE INDEX IF NOT EXISTS expiry_idx ON jobs(offer_id) WHERE kind='expire';
CREATE INDEX IF NOT EXISTS due_idx ON jobs(due);

CREATE TABLE IF NOT EXISTS slots(
  rider_id TEXT NOT NULL REFERENCES actors(id), slot_no INTEGER NOT NULL,
  order_id TEXT UNIQUE REFERENCES orders(id), offer_id TEXT UNIQUE REFERENCES offers(id),
  state TEXT NOT NULL DEFAULT 'FREE' CHECK(state IN ('FREE','RESERVED','OCCUPIED')),
  PRIMARY KEY(rider_id,slot_no),
  CHECK((state='FREE' AND order_id IS NULL AND offer_id IS NULL)
     OR (state<>'FREE' AND order_id IS NOT NULL AND offer_id IS NOT NULL))
);
CREATE TRIGGER IF NOT EXISTS slot_limit BEFORE INSERT ON slots
WHEN new.slot_no<1 OR new.slot_no>(SELECT capacity FROM actors WHERE id=new.rider_id)
BEGIN SELECT raise(ABORT,'slot outside capacity'); END;
CREATE TABLE IF NOT EXISTS assignments(
  order_id TEXT PRIMARY KEY REFERENCES orders(id), rider_id TEXT NOT NULL REFERENCES actors(id),
  offer_id TEXT UNIQUE NOT NULL REFERENCES offers(id), accepted REAL NOT NULL, completed REAL
);
CREATE TABLE IF NOT EXISTS occupancy(
  id INTEGER PRIMARY KEY, rider_id TEXT NOT NULL, order_id TEXT NOT NULL, state TEXT NOT NULL, at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS occupancy_idx ON occupancy(rider_id,id);
CREATE TRIGGER IF NOT EXISTS slot_log AFTER UPDATE OF state ON slots WHEN new.state<>old.state BEGIN
  INSERT INTO occupancy(rider_id,order_id,state,at)
  VALUES(new.rider_id,coalesce(new.order_id,old.order_id),new.state,(julianday('now')-2440587.5)*86400);
END;

CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
  kind TEXT NOT NULL, at REAL NOT NULL, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS stream_idx ON events(order_id,id);
CREATE TABLE IF NOT EXISTS support_log(
  id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
  reason TEXT NOT NULL, tools TEXT NOT NULL, at REAL NOT NULL
);
PRAGMA user_version=1;
