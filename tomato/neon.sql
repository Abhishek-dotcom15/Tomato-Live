-- Initial schema for a dedicated Neon Postgres database (PostgreSQL 14+).
-- Run this script as a single transaction. Concurrent cold starts share a
-- transaction-scoped lock, including when using Neon's pooled endpoint.
SELECT pg_advisory_xact_lock(7466202601);
SET LOCAL search_path = public;

-- The GiST rectangle narrows candidates. This haversine calculation ranks
-- those candidates by great-circle distance in metres, as in db.distance.
CREATE OR REPLACE FUNCTION public.distance(
  lat1 float8, lng1 float8, lat2 float8, lng2 float8
) RETURNS float8 LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $distance$
  SELECT 12742000.0 * asin(sqrt(least(1.0, greatest(0.0,
    power(sin((radians(lat1) - radians(lat2)) / 2.0), 2)
    + cos(radians(lat1)) * cos(radians(lat2))
    * power(sin(radians(lng1 - lng2) / 2.0), 2)
  ))))
$distance$;

CREATE TABLE IF NOT EXISTS public.actors (
  id text PRIMARY KEY,
  scope text NOT NULL,
  role text NOT NULL CHECK (role IN ('customer','restaurant','rider')),
  capacity integer NOT NULL DEFAULT 0,
  lat float8 NOT NULL,
  lng float8 NOT NULL
);
CREATE INDEX IF NOT EXISTS actors_scope ON public.actors(scope,role);

CREATE TABLE IF NOT EXISTS public.locations (
  pk bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rider_id text UNIQUE NOT NULL REFERENCES public.actors(id),
  lat float8 NOT NULL,
  lng float8 NOT NULL,
  seen float8 NOT NULL
);
CREATE INDEX IF NOT EXISTS location_point_idx ON public.locations USING gist (point(lng,lat));

CREATE TABLE IF NOT EXISTS public.orders (
  id text PRIMARY KEY,
  scope text NOT NULL,
  customer_id text NOT NULL REFERENCES public.actors(id),
  restaurant_id text NOT NULL REFERENCES public.actors(id),
  total integer NOT NULL CHECK (total>0),
  items text NOT NULL,
  lat float8 NOT NULL,
  lng float8 NOT NULL,
  created float8 NOT NULL,
  stage_since float8 NOT NULL,
  promised_at float8 NOT NULL,
  status text NOT NULL CHECK (status IN
    ('PLACED','ACCEPTED','READY','PICKED_UP','DELIVERED','CANCELLED')),
  paid integer NOT NULL DEFAULT 0 CHECK (paid IN (0,1)),
  rider_id text REFERENCES public.actors(id),
  route_id text,
  stop_no integer,
  no_rider integer NOT NULL DEFAULT 0 CHECK (no_rider IN (0,1)),
  surge integer NOT NULL DEFAULT 0 CHECK (surge IN (0,1)),
  idem text NOT NULL,
  fingerprint text NOT NULL,
  UNIQUE (customer_id,idem),
  CHECK (paid=1 OR status IN ('PLACED','CANCELLED')),
  CHECK (rider_id IS NOT NULL OR status NOT IN ('PICKED_UP','DELIVERED'))
);
CREATE INDEX IF NOT EXISTS ready_idx ON public.orders(scope,restaurant_id,status);
CREATE INDEX IF NOT EXISTS rider_idx ON public.orders(rider_id,status);
CREATE INDEX IF NOT EXISTS route_idx ON public.orders(route_id,status);

CREATE TABLE IF NOT EXISTS public.payments (
  id text PRIMARY KEY,
  order_id text UNIQUE NOT NULL REFERENCES public.orders(id),
  amount integer NOT NULL,
  received float8 NOT NULL
);
CREATE TABLE IF NOT EXISTS public.offers (
  id text PRIMARY KEY,
  order_id text NOT NULL REFERENCES public.orders(id),
  rider_id text NOT NULL REFERENCES public.actors(id),
  issued float8 NOT NULL,
  expires float8 NOT NULL,
  status text NOT NULL CHECK (status IN ('PENDING','ACCEPTED','EXPIRED','CANCELLED')),
  surge integer NOT NULL DEFAULT 0 CHECK (surge IN (0,1))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON public.offers(order_id) WHERE status='PENDING';
CREATE INDEX IF NOT EXISTS incoming_idx ON public.offers(rider_id,status,expires);
CREATE INDEX IF NOT EXISTS offer_history ON public.offers(order_id,status,rider_id);

CREATE TABLE IF NOT EXISTS public.jobs (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('dispatch','expire')),
  order_id text NOT NULL REFERENCES public.orders(id),
  offer_id text REFERENCES public.offers(id),
  due float8 NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS dispatch_idx ON public.jobs(order_id) WHERE kind='dispatch';
CREATE UNIQUE INDEX IF NOT EXISTS expiry_idx ON public.jobs(offer_id) WHERE kind='expire';
CREATE INDEX IF NOT EXISTS due_idx ON public.jobs(due,id);

CREATE TABLE IF NOT EXISTS public.slots (
  rider_id text NOT NULL REFERENCES public.actors(id),
  slot_no integer NOT NULL,
  order_id text UNIQUE REFERENCES public.orders(id),
  offer_id text UNIQUE REFERENCES public.offers(id),
  state text NOT NULL DEFAULT 'FREE' CHECK (state IN ('FREE','RESERVED','OCCUPIED')),
  PRIMARY KEY (rider_id,slot_no),
  CHECK ((state='FREE' AND order_id IS NULL AND offer_id IS NULL)
      OR (state<>'FREE' AND order_id IS NOT NULL AND offer_id IS NOT NULL))
);

CREATE OR REPLACE FUNCTION public.check_slot_capacity() RETURNS trigger
LANGUAGE plpgsql AS $capacity$
BEGIN
  IF NEW.slot_no < 1 OR NEW.slot_no > (
    SELECT capacity FROM public.actors WHERE id = NEW.rider_id
  ) THEN
    RAISE EXCEPTION 'slot outside capacity' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$capacity$;

CREATE OR REPLACE TRIGGER slot_limit
BEFORE INSERT OR UPDATE OF slot_no,rider_id ON public.slots
FOR EACH ROW EXECUTE FUNCTION public.check_slot_capacity();

CREATE TABLE IF NOT EXISTS public.assignments (
  order_id text PRIMARY KEY REFERENCES public.orders(id),
  rider_id text NOT NULL REFERENCES public.actors(id),
  offer_id text UNIQUE NOT NULL REFERENCES public.offers(id),
  accepted float8 NOT NULL,
  completed float8
);
CREATE TABLE IF NOT EXISTS public.occupancy (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rider_id text NOT NULL,
  order_id text NOT NULL,
  state text NOT NULL,
  at float8 NOT NULL
);
CREATE INDEX IF NOT EXISTS occupancy_idx ON public.occupancy(rider_id,id);

CREATE OR REPLACE FUNCTION public.log_slot_transition() RETURNS trigger
LANGUAGE plpgsql AS $occupancy$
BEGIN
  INSERT INTO public.occupancy(rider_id,order_id,state,at)
  VALUES (NEW.rider_id, coalesce(NEW.order_id, OLD.order_id),
          NEW.state, extract(epoch FROM clock_timestamp()));
  RETURN NEW;
END;
$occupancy$;

CREATE OR REPLACE TRIGGER slot_log
AFTER UPDATE OF state ON public.slots FOR EACH ROW
WHEN (NEW.state <> OLD.state)
EXECUTE FUNCTION public.log_slot_transition();

CREATE TABLE IF NOT EXISTS public.events (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  order_id text NOT NULL REFERENCES public.orders(id),
  kind text NOT NULL,
  at float8 NOT NULL,
  body text NOT NULL
);
CREATE INDEX IF NOT EXISTS stream_idx ON public.events(order_id,id);

CREATE TABLE IF NOT EXISTS public.support_log (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  order_id text NOT NULL REFERENCES public.orders(id),
  reason text NOT NULL,
  tools text NOT NULL,
  at float8 NOT NULL
);
CREATE INDEX IF NOT EXISTS support_log_idx ON public.support_log(order_id,at);
CREATE INDEX IF NOT EXISTS customer_orders_idx ON public.orders(customer_id);
CREATE INDEX IF NOT EXISTS order_jobs_idx ON public.jobs(order_id,due);
