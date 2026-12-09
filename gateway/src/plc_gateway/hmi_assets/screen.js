"use strict";

const title = document.querySelector("#title");
const controller = document.querySelector("#controller");
const connection = document.querySelector("#connection");
const tags = document.querySelector("#tags");
const timestamp = document.querySelector("#timestamp");
const attribution = document.querySelector("#attribution");
const form = document.querySelector("#auth");
const tokenInput = document.querySelector("#token");

let manifest;
let token = "";
let cards = new Map();

form.addEventListener("submit", (event) => {
  event.preventDefault();
  token = tokenInput.value;
  tokenInput.value = "";
  form.hidden = true;
});

function connectionStatus(text, error = false) {
  connection.textContent = text;
  connection.dataset.error = String(error);
}

function buildCards(config) {
  title.textContent = config.title;
  document.title = config.title;
  controller.textContent = config.controller;
  attribution.textContent = config.generated_by ?? "";
  attribution.hidden = !attribution.textContent;
  cards = new Map();
  tags.replaceChildren();
  for (const item of config.widgets) {
    const card = document.createElement("article");
    const heading = document.createElement("h2");
    const value = document.createElement("p");
    const note = document.createElement("p");
    heading.textContent = item.title;
    value.className = "value";
    note.className = "note";
    card.append(heading, value, note);
    tags.append(card);
    cards.set(item.alias, { item, card, value, note });
  }
}

function unavailable(card, reason) {
  card.value.textContent = "—";
  card.note.textContent = reason;
  card.card.dataset.state = "unavailable";
}

function renderSample(sample) {
  const rows = new Map(sample.tags.map((row) => [row.tag, row]));
  for (const [alias, card] of cards) {
    const row = rows.get(alias);
    if (!row || row.status !== "ok" || row.value == null) {
      unavailable(card, row?.error ?? "Unavailable");
      continue;
    }
    const value = typeof row.value === "string" ? row.value : JSON.stringify(row.value);
    card.value.textContent = card.item.unit ? `${value} ${card.item.unit}` : value;
    const configured = card.item.alarm_when != null;
    const known = typeof row.value === "boolean";
    const active = configured && known && row.value === (card.item.alarm_when === "true");
    card.card.dataset.state = active ? "alarm" : "normal";
    card.note.textContent = active ? "Alarm active" : configured && !known ? "Alarm status unavailable" : "";
  }
  timestamp.dateTime = sample.completed_at;
  timestamp.textContent = `Last sample ${new Date(sample.completed_at).toLocaleString()}`;
  const unreadable = [...cards.values()].some(({ card }) => card.dataset.state === "unavailable");
  if (sample.simulated) {
    connectionStatus(unreadable ? "Simulation · partial data" : "Simulation", unreadable);
  } else {
    connectionStatus(unreadable ? "Partial data" : "Live data", unreadable);
  }
}

async function request(path, body) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method: body ? "POST" : "GET",
    headers,
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    signal: AbortSignal.timeout(5000),
  });
  if (response.status === 401) {
    form.hidden = false;
    throw new Error("Authentication required");
  }
  if (!response.ok) throw new Error(`Read unavailable (HTTP ${response.status})`);
  return response.json();
}

async function poll() {
  try {
    if (!form.hidden) return;
    if (!manifest) {
      manifest = await request("/hmi/manifest");
      buildCards(manifest);
    }
    const sample = await request("/v1/read", {
      controller: manifest.controller,
      tags: manifest.widgets.map((item) => item.alias),
    });
    renderSample(sample);
  } catch (error) {
    connectionStatus(error.message, true);
    timestamp.removeAttribute("datetime");
    timestamp.textContent = "";
    for (const card of cards.values()) unavailable(card, "No current sample");
  } finally {
    window.setTimeout(poll, 2000);
  }
}

poll();
