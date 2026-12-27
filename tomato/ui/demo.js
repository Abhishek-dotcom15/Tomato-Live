"use strict";

// This client takes turns as the customer, the restaurant, and the riders.
// The server always decides eligibility, assignment, order status and ETA.
const $ = id => document.getElementById(id);
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const stages = [...$("progress").children];
const controls = [...$("questions").elements];
const start = $("start");
const auto = $("auto");
const pickup = {lat:12.9716, lng:77.5946};
const shopPoint = [162,336], homePoint = [590,164];
const points = [[293,407], [389,90]];
const names = ["Ravi", "Maya"];
const road = $("road");
const lengthOfTrip = road.getTotalLength();
const positionScale = 0.000015;
let active, stage, playing, paused, busy, nextTimer;

// One affine projection is shared by test pings, the address, and the map.
function coordinates([x, y]) {
  return {lat:pickup.lat + (shopPoint[1]-y)*positionScale,
          lng:pickup.lng + (x-shopPoint[0])*positionScale};
}

function distanceToPickup(point) {
  const {lat,lng} = coordinates(point);
  const rad = Math.PI / 180;
  const a = Math.sin((lat-pickup.lat)*rad/2)**2 +
    Math.cos(lat*rad)*Math.cos(pickup.lat*rad)*Math.sin((lng-pickup.lng)*rad/2)**2;
  return Math.round(12742000 * Math.asin(Math.sqrt(a))) + " m";
}

async function api(path, token, payload, extra = {}) {
  const headers = {...extra};
  if (token) headers.Authorization = "Bearer " + token;
  const post = payload !== undefined;
  if (post) headers["Content-Type"] = "application/json";
  const response = await fetch("/api" + path, {
    method:post ? "POST" : "GET", headers,
    body:typeof payload === "string" ? payload : JSON.stringify(payload),
    signal:AbortSignal.timeout(12000)
  });
  const data = await response.json();
  if (!response.ok) {
    if (data.error?.code === "DISABLED") {
      throw new Error("Demo actors are disabled on this server. The API documentation remains available.");
    }
    throw new Error(data.error?.message || "Request failed (" + response.status + ").");
  }
  return data;
}

async function pay(order) {
  // Public contest fixture, valid only for synthetic payments in this demo.
  const raw = JSON.stringify({id:crypto.randomUUID(), type:"payment.succeeded",
    data:{order_id:order.id, amount:order.total}});
  const enc = new TextEncoder();
  const t = Math.floor(Date.now() / 1000);
  const key = await crypto.subtle.importKey("raw", enc.encode("whsec_aiopen_r2_test"),
    {name:"HMAC", hash:"SHA-256"}, false, ["sign"]);
  const bytes = await crypto.subtle.sign("HMAC", key, enc.encode(t + "." + raw));
  const hex = Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2,"0")).join("");
  return api("/payments/webhook", null, raw, {"X-Signature":"t=" + t + ",v1=" + hex});
}

function connection(text, state) {
  if ($("connection").textContent === text) return;
  $("connection").textContent = text;
  $("connection").dataset.state = state;
}

function button(el,label,icon) {
  el.querySelector("span").textContent = label;
  el.querySelector("use").setAttribute("href","#i-" + icon);
}
function log(message) {
  const event = document.createElement("li");
  const time = document.createElement("time");
  const now = new Date();
  time.dateTime = now.toISOString();
  time.textContent = now.toLocaleTimeString("en-GB");
  event.append(time, document.createTextNode(message));
  $("events").append(event);
}
function locate(x, y) {
  $("driver").style.transform = "translate(" + (100*x/760) + "%," + (100*y/540) + "%)";
}

function render(run,order) {
  if (active !== run || order.id !== run.id || run.ended) return;
  const rank = {PLACED:order.paid?1:0, ACCEPTED:2, READY:order.rider_id?4:3,
    PICKED_UP:5, DELIVERED:6}[order.status];
  if (rank === undefined || rank < run.rank) return;
  if (rank > run.rank) {
    log(["You placed the order.", "The test payment was verified.",
      "Forno Pizza accepted the order.", "The kitchen marked your pizza ready.",
      "Ravi accepted the delivery.", "Ravi picked up the pizza.",
      "Your pizza arrived. The rider now has room for another order."][rank]);
    run.rank = rank;
  }
  // Ignore a delayed event from before the last location already shown.
  if (order.last_seen && order.last_seen < run.seen) return;
  run.seen = order.last_seen || run.seen;
  $("eta").textContent = order.stale ? "Signal lost" : order.eta_seconds == null ?
    "Updating…" : order.eta_seconds < 60 ? "< 1 min" : Math.ceil(order.eta_seconds/60) + " min";
  if (order.rider && !order.stale) {
    const x = shopPoint[0] + (order.rider.lng-pickup.lng)/positionScale;
    const y = shopPoint[1] - (order.rider.lat-pickup.lat)/positionScale;
    locate(x,y);
    if (order.status === "PICKED_UP") {
      const progress = run.positions.find(item => Math.hypot(x-item.x,y-item.y)<.2);
      if (progress) {
        document.querySelector(".travelled").style.strokeDasharray = progress.distance+" 2000";
        if (!run.moved) {
          run.moved = true;
          log("Ravi is sharing locations. Your arrival estimate updates along the way.");
        }
      }
    }
  }
}

// EventSource has no bearer-header option. Decode SSE across arbitrary chunk boundaries.
async function track(run) {
  const response = await fetch("/api" + run.path + "/track", {
    headers:{Authorization:"Bearer " + run.customer.token, Accept:"text/event-stream"},
    signal:run.stream.signal
  });
  if (!response.ok || !response.body) throw new Error("Stream unavailable");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  while (active === run && !run.stream.signal.aborted) {
    const {done,value} = await reader.read();
    if (done) break;
    run.received = Date.now();
    pending += decoder.decode(value, {stream:true});
    const frames = pending.split(/\r?\n\r?\n/);
    pending = frames.pop();
    for (const frame of frames) {
      const line = frame.split(/\r?\n/).find(item => item.startsWith("data:"));
      if (!line || active !== run || run.stream.signal.aborted) continue;
      const order = JSON.parse(line.slice(5));
      if (order.id !== run.id) continue;
      run.received = Date.now();
      if (run.ended || run.rank === 6) return;
      $("count").textContent = ++run.count;
      connection("Live updates", "live");
      render(run, order);
    }
  }
}

function follow(run) {
  // SSE sends heartbeats every 10 s, including while the user reads a step.
  // If the stream ends, fall back to snapshots without advancing the story.
  track(run).catch(()=>{}).finally(()=>{run.closed = true});
  run.timer = setInterval(async () => {
    if (run.fetching || run.ended || run.rank === 6) return;
    if (!run.closed && Date.now()-run.received < 15000) return;
    run.stream.abort();
    connection("Checking for updates","waiting");
    // An idle or hidden tab needs no polling. The next action refreshes
    // the order, including after a long pause.
    if (document.hidden || !busy || paused) return;
    run.fetching = true;
    try {
      render(run, await api(run.path,run.customer.token));
    } catch {
      if (active === run && !run.ended) connection("Reconnecting","waiting");
    } finally { run.fetching = false; }
  }, 1600);
}

function stop(run) {
  clearTimeout(nextTimer);
  if (!run) return;
  run.ended = true;
  clearInterval(run.timer);
  run.stream.abort();
}

const screens = {
  order: [0,"Customer","Place your order",
    "You're the customer. Send your pizza order to the restaurant with a simulated payment.",
    "Place demo order","arrow"],
  kitchen: [1,"Restaurant","Your pizza is in the oven",
    "Forno Pizza accepted your paid order. Now you’re the chef. Mark the pizza ready so we can find a rider.",
    "Pizza is ready","arrow"],
  match: [2,"Rider selection","Ravi accepted the offer",
    "Both riders are online and have room for your pizza. Ravi is closer to the restaurant, so he got the first offer.",
    "Send Ravi to the restaurant","arrow"],
  pickup: [3,"Rider","Ravi picked up your pizza",
    "Start the ride to your home. Each time Ravi shares his location, the map and your arrival estimate update.",
    "Start the delivery","play"],
  trip: [3,"Customer","Your pizza is on the way",
    "Follow Ravi’s red scooter home. The demo speeds up the trip, so each minute on the estimate takes just a few seconds.",
    "View order activity","history"],
  delivered: [4,"Customer","Your pizza has arrived!",
    "Ravi delivered your pizza. His location is now private, and he has room for another order. Open Activity to review the journey.",
    "Try another order","restart"]
};

function autoLabel() {
  const running = stage === "trip" ? !paused : playing;
  const label = running ? "Pause demo" : stage === "order" ? "Play full demo" :
    stage === "delivered" ? "Replay demo" : paused ? "Resume demo" : "Auto-play";
  button(auto,label,running ? "pause" : "play");
}

function show(key) {
  stage = key;
  document.body.dataset.stage = key;
  const [index,role,title,explain,label,icon] = screens[key];
  stages.forEach((el,i) => {
    const done = i < index || key === "delivered";
    el.classList.toggle("done",done);
    if (i === index) el.setAttribute("aria-current","step");
    else el.removeAttribute("aria-current");
    const use = el.querySelector("use");
    el.dataset.icon ||= use.getAttribute("href");
    use.setAttribute("href",done ? "#i-check" : el.dataset.icon);
  });
  $("step").textContent = "Step " + (index+1) + " of 5";
  $("title").textContent = title;
  $("role").textContent = role;
  $("explain").textContent = explain;
  $("match-result").hidden = key !== "match";
  $("arrival").hidden = !["pickup","trip"].includes(key);
  $("activity").hidden = $("help-order").hidden = key === "order";
  $("safety").hidden = key !== "order";
  button(start,label,icon);
  autoLabel();
}

function reset() {
  stop(active);
  active = undefined;
  busy = playing = paused = false;
  $("events").replaceChildren();
  $("error").hidden = $("reply").hidden = true;
  $("question").value = "";
  $("count").textContent = "0";
  $("reference").textContent = "Illustrated route · Simulated riders and payment";
  $("driver").className = "vehicle stopped";
  locate(...points[0]);
  document.querySelector(".travelled").style.strokeDasharray = "";
  controls.forEach(el => el.disabled = false);
  auto.disabled = start.disabled = false;
  connection("Route preview","preview");
  show("order");
}


// In guided mode every major transition waits for an explicit choice. The
// rider accepts promptly after the real queue delivers an offer. Stopping
// before that acceptance would let the server's 30 s deadline expire.
async function create(run) {
  if (!window.crypto?.subtle || !crypto.randomUUID)
    throw new Error("Open this page over HTTPS or localhost to use the demo payment.");
  const actors = await api("/eval/actors",null,{
    riders:2, restaurants:1, customers:1, near:pickup, rider_capacity:2
  });
  const {riders,restaurants:[restaurant],customers:[customer]} = actors;
  const order = await api("/orders",customer.token,{
    restaurant_id:restaurant.id, items:[{sku:"meal",quantity:1}], dropoff:coordinates(homePoint)
  },{"Idempotency-Key":crypto.randomUUID()});
  const path = "/orders/" + order.id;
  Object.assign(run,{riders,restaurant,customer,id:order.id,path,received:Date.now(),
    status:(actor,status)=>api(path+"/status",actor.token,{status})});
  $("price").textContent = "₹" + order.total/100;
  $("reference").textContent = "Order #" + order.id.slice(0,8).toUpperCase() + " · Simulated payment and trip";
  $("log-order").textContent = "Order #" + order.id.slice(0,8).toUpperCase() + " · Margherita pizza";
  render(run,order);
  follow(run);
  button(start,"Verifying test payment","restart");
  await pay(order);
  render(run,await api(path,customer.token));
  button(start,"Sending to the kitchen","restart");
  render(run,await run.status(restaurant,"ACCEPTED"));
  show("kitchen");
}

function ping(rider,point) {
  return api("/riders/"+rider.id+"/location",rider.token,coordinates(point));
}

async function match(run) {
  // Refresh both positions at the time of the search, even after a long read.
  await Promise.all(run.riders.map((rider,i)=>ping(rider,points[i])));
  render(run,await run.status(run.restaurant,"READY"));
  $("d1").textContent = distanceToPickup(points[0]);
  $("d2").textContent = distanceToPickup(points[1]);
  button(start,"Comparing two riders","restart");
  const paths = run.riders.map(r=>"/riders/"+r.id+"/offers");
  for (let attempt=0;attempt<32;attempt++) {
    const inboxes = await Promise.all(paths.map((path,i)=>api(path,run.riders[i].token)));
    const i = inboxes.findIndex(box=>box.offers.some(o=>o.order_id === run.id));
    if (i !== -1) {
      const offer = inboxes[i].offers.find(o=>o.order_id === run.id);
      run.rider = run.riders[i];
      log(names[i] + " received the offer to collect your order.");
      const assigned = await api(paths[i]+"/"+offer.offer_id+"/accept",run.rider.token,{});
      if (assigned.rider_id !== run.rider.id || i !== 0)
        throw new Error("The nearest rider could not take this delivery. Try a fresh order.");
      render(run,assigned);
      $("driver").classList.remove("stopped");
      show("match");
      return;
    }
    await wait(450);
  }
  throw new Error("No rider offer arrived in time. Try a fresh order in a moment.");
}

async function move(run,point) {
  const receipt = await ping(run.rider,point);
  // A stalled or unavailable event stream cannot leave a stationary marker.
  await wait(520);
  if (run.seen < receipt.seen && !run.ended) render(run,await api(run.path,run.customer.token));
}

async function collect(run) {
  button(start,"Ravi is heading to Forno Pizza","restart");
  await move(run,[272,312]);
  await wait(750);
  await move(run,shopPoint);
  await wait(750);
  render(run,await run.status(run.rider,"PICKED_UP"));
  show("pickup");
}

async function ride(run) {
  paused = false;
  show("trip");
  start.disabled = false;
  for (let n=1;n<=14;n++) {
    await wait(670);
    while (paused) await wait(180);
    const distance = lengthOfTrip*n/14;
    const {x,y} = road.getPointAtLength(distance);
    run.positions.push({x,y,distance});
    await move(run,[x,y]);
  }
  await wait(1000);
  while (paused) await wait(180);
  auto.disabled = true;
  const final = await run.status(run.rider,"DELIVERED");
  // Allow the terminal stream event to arrive before closing the transport.
  await wait(400);
  render(run,final);
  stop(run);
  playing = paused = false;
  connection("Delivered","done");
  show("delivered");
}

function fail(error) {
  stop(active);
  paused = playing = false;
  connection("Demo stopped","waiting");
  $("error").textContent = error.message || "The connection was interrupted. Please try again.";
  $("error").hidden = false;
  button(start,"Restart demo","restart");
  auto.disabled = true;
  $("arrival").hidden = true;
  $("driver").classList.add("stopped");
}

function schedule() {
  clearTimeout(nextTimer);
  if (playing && !busy && !["trip","order","delivered"].includes(stage)) {
    nextTimer = setTimeout(advance,stage === "match" ? 5600 : 4200);
  }
}

async function advance() {
  if (busy) return;
  if (stage === "delivered" || !$("error").hidden) return reset();
  clearTimeout(nextTimer);
  busy = start.disabled = true;
  try {
    if (stage === "order") {
      active = {stream:new AbortController(),count:0,seen:0,rank:-1,positions:[]};
      connection("Connecting","waiting");
      button(start,"Placing your order","restart");
      await create(active);
    } else if (stage === "kitchen") {
      button(start,"Looking for riders","restart");
      await match(active);
    } else if (stage === "match") {
      await collect(active);
    } else if (stage === "pickup") {
      await ride(active);
    }
  } catch (e) {
    fail(e);
  } finally {
    start.disabled = busy = false;
    auto.disabled = !$("error").hidden;
    schedule();
  }
}

start.addEventListener("click",()=>{
  if (!$("error").hidden) return reset();
  if (stage === "trip") return openLog();
  playing = false;
  autoLabel();
  advance();
});
auto.addEventListener("click",()=>{
  if (stage === "delivered") reset();
  if (stage === "trip") {
    paused = !paused;
    $("title").textContent = paused ? "Ride paused" : screens.trip[2];
    $("explain").textContent = paused ?
      "Ravi will wait here. Resume the demo when you’re ready to follow the rest of the trip." : screens.trip[3];
  } else {
    playing = !playing;
    clearTimeout(nextTimer);
    if (playing) advance();
  }
  autoLabel();
});

function openLog() {
  $("tech").textContent = "Order " + active.id + ". " + active.count +
    " live messages received using server-sent events (SSE). " +
    ($("connection").dataset.state==="waiting"?"Using regular order checks while the stream is unavailable.":"");
  $("log").showModal();
}

$("activity").addEventListener("click",openLog);
$("guide").addEventListener("click",()=>$("how").showModal());
$("help-order").addEventListener("click",()=>$("support").showModal());
document.querySelectorAll("[data-close]").forEach(el=>
  el.addEventListener("click",()=>el.closest("dialog").close()));
document.querySelectorAll("dialog").forEach(el=>el.addEventListener("click",event=>{
  const rect = el.getBoundingClientRect();
  if (event.target === el && (event.clientX<rect.left || event.clientX>rect.right ||
    event.clientY<rect.top || event.clientY>rect.bottom)) el.close();
}));
function expand() {
  const on = document.body.classList.toggle("enlarged");
  const btn = $("expand");
  btn.setAttribute("aria-pressed",String(on));
  btn.setAttribute("aria-label",btn.title=on?"Close expanded map":"Expand map");
  btn.querySelector("use").setAttribute("href",on?"#i-close":"#i-expand");
  for (const el of document.querySelectorAll("header,.intro,#progress,.story,footer")) el.inert = on;
  btn.focus({preventScroll:true});
}
$("expand").addEventListener("click",expand);
document.addEventListener("keydown",e=>{
  if (e.key==="Escape" && !document.querySelector("dialog[open]") && document.body.classList.contains("enlarged"))
    expand();
});
document.addEventListener("click",event=>{
  if (event.target === document.body && document.body.classList.contains("enlarged")) expand();
});

async function ask(question) {
  const run = active;
  if (!run?.id || !question.trim() || run.asking) return;
  run.asking = true;
  controls.forEach(el => el.disabled = true);
  $("reply").hidden = false;
  $("asked").textContent = question.trim();
  $("source").hidden = true;
  $("source").open = false;
  $("answer").textContent = "Checking the order…";
  $("trace").textContent = "";
  try {
    const data = await api("/support/ask", run.customer.token, {order_id:run.id, question});
    if (run !== active) return;
    $("answer").textContent = data.answer.replace(/Last reported rider position: [0-9., -]+\. /, "Ravi’s last reported position is on the map. ");
    $("source").hidden = false;
    $("facts").textContent = data.tool_calls.includes("get_delay_evidence") ?
      "I checked the current order, promised time, rider offers and location history." :
      "I checked the latest status and arrival estimate for this order.";
    $("trace").textContent = new Date().toLocaleTimeString("en-GB") + " · " + data.tool_calls.join(" → ");
    $("question").value = "";
  } catch (error) {
    if (run === active) $("answer").textContent = error.message;
  } finally {
    run.asking = false;
    if (run === active) controls.forEach(el => el.disabled = false);
  }
}
$("questions").addEventListener("submit", event => {
  event.preventDefault();
  ask($("question").value);
});
document.querySelectorAll(".choices button").forEach(button =>
  button.addEventListener("click", () => ask(button.textContent)));

reset();
