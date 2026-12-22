"use strict";

const $ = (selector) => document.querySelector(selector);
let meta = null;
let requestNumber = 0;

// The API returns integer kopecks; split with integer arithmetic for display.
function money(kopecks) {
  const abs = BigInt(Math.abs(kopecks));
  const rubles = (abs / 100n).toLocaleString("ru-RU");
  const rest = abs % 100n;
  return `${kopecks < 0 ? "−" : ""}${rubles}${rest ? "," + String(rest).padStart(2, "0") : ""} ₽`;
}
const percent = (value) => (value === null ? "н/д" : value.replace(".", ",") + " %");
const ruDate = (iso) => iso.split("-").reverse().join(".");
const tone = (value) => (value < 0 ? "bad" : "good");

// All text goes through textContent, so stored values are never parsed as HTML.
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

function table(headers, rows) {
  if (!rows.length) return el("p", { class: "empty" }, "Нет данных за выбранный период.");
  return el("table", {},
    el("thead", {}, el("tr", {}, ...headers.map((h) => el("th", { scope: "col" }, h)))),
    el("tbody", {}, ...rows.map((row) => el("tr", {}, ...row.map((cell) =>
      cell instanceof Node ? el("td", {}, cell) : el("td", {}, String(cell)))))));
}
const fill = (selector, ...nodes) => $(selector).replaceChildren(...nodes);
const signed = (value) => el("span", { class: tone(value) }, money(value));

function bars(items) {
  const max = Math.max(1, ...items.map(([, value]) => Math.abs(value)));
  return items.map(([name, value]) => {
    const line = el("div", { class: "fill" + (value < 0 ? " bad" : "") });
    line.style.width = `${(Math.abs(value) / max) * 100}%`;
    return el("div", { class: "bar" },
      el("div", {}, el("span", {}, name), el("span", {}, money(value))),
      el("div", { class: "track" }, line));
  });
}

function render(data) {
  const s = data.summary;
  const card = (title, value, cls = "") =>
    el("div", { class: "card " + cls + (value.length > 18 ? " wide" : "") }, el("span", {}, title), el("strong", {}, value));
  fill("#cards",
    card("Выручка", money(s.revenue), "main"),
    card("Прибыль", money(s.profit), "main " + tone(s.profit)),
    card("Маржинальность", percent(s.margin), "main"),
    card("Себестоимость продаж (FIFO)", money(s.cogs)),
    card("Расходы маркетплейсов", money(s.expenses)),
    card("Стоимость товарных остатков", money(s.inventory_value)),
    card("Остаток товаров", `${s.inventory_quantity} шт.`),
    card("Закупки за период", money(s.procurement)));

  fill("#chart-products", ...bars(data.products.map((p) => [p.name, p.profit])));
  fill("#chart-markets", ...bars(data.marketplaces.map((m) => [m.name, m.profit])));
  fill("#chart-costs", ...bars([["Себестоимость", s.cogs], ["Комиссия", s.commission],
    ["Логистика", s.logistics], ["Реклама", s.advertising]]));

  const headers = ["Продано, шт.", "Выручка", "Себестоимость", "Расходы МП", "Прибыль", "Маржа"];
  const figures = (x) => [x.quantity, money(x.revenue), money(x.cogs), money(x.expenses),
    signed(x.profit), percent(x.margin)];
  fill("#t-products", table(["Товар", ...headers], data.products.map((p) => [p.name, ...figures(p)])));
  fill("#t-markets", table(["Маркетплейс", ...headers],
    data.marketplaces.map((m) => [m.name, ...figures(m)])));
  const costs = (name, x) =>
    [name, money(x.commission), money(x.logistics), money(x.advertising), money(x.expenses)];
  fill("#t-expenses", table(["Маркетплейс", "Комиссия", "Логистика", "Реклама", "Всего"],
    [...data.marketplaces.map((m) => costs(m.name, m)), costs("Итого", s)]));
  fill("#t-stock", table(["Товар", "Остаток, шт.", "Стоимость", "Партии (остаток × цена)"],
    data.products.map((p) => [p.name, p.stock_quantity, money(p.stock_value),
      p.stock_batches.map((b) => `№${b.purchase_id}: ${b.quantity} × ${money(b.unit_cost)}`)
        .join("; ") || "—"])));

  fill("#t-purchases", table(
    ["Дата", "Партия", "Товар", "Количество", "Цена", "Сумма", "Остаток на конец периода"],
    data.purchases.map((p) => [ruDate(p.date), `№${p.id}`, p.product, p.quantity,
      money(p.unit_cost), money(p.total), p.remaining])));
  fill("#t-sales", table(
    ["Дата", "Продажа", "Маркетплейс", "Товар", "Количество", "Цена", "Выручка", "Прибыль"],
    data.sales.map((x) => [ruDate(x.date), `№${x.id}`, x.marketplace, x.product, x.quantity,
      money(x.unit_price), money(x.revenue), signed(x.profit)])));

  // Keep opened calculation blocks open across refreshes.
  const open = new Set([...document.querySelectorAll("#sale-details details[open]")]
    .map((d) => d.dataset.id));
  const details = data.sales.map((x) => {
    const node = el("details", { "data-id": x.id },
      el("summary", {}, `${ruDate(x.date)} · ${x.marketplace} · ${x.product} · ${x.quantity} шт. — прибыль ${money(x.profit)}`),
      el("div", { class: "scroll" }, el("h3", {}, "Списание партий по FIFO"),
        table(["Партия", "Дата поступления", "Количество", "Цена закупки", "Себестоимость"],
          x.allocations.map((a) => [`№${a.purchase_id}`, ruDate(a.purchase_date), a.quantity,
            money(a.unit_cost), money(a.cost)]))),
      el("div", { class: "scroll" }, el("h3", {}, "Расчёт результата"),
        table(["Статья", "Сумма"], [
          [`Выручка (${x.quantity} × ${money(x.unit_price)})`, money(x.revenue)],
          ["Себестоимость (FIFO)", money(x.cogs)],
          ["Комиссия", money(x.commission)],
          ["Логистика", money(x.logistics)],
          ["Реклама", money(x.advertising)],
          ["Все затраты", money(x.total_costs)],
          ["Прибыль", signed(x.profit)],
          ["Маржинальность", percent(x.margin)]])));
    node.open = open.has(String(x.id));
    return node;
  });
  fill("#sale-details", ...(details.length ? details
    : [el("p", { class: "empty" }, "Нет продаж за выбранный период.")]));
}

async function request(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("Сервер недоступен. Проверьте, что приложение запущено.");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof body.detail === "string" ? body.detail : `Ошибка сервера (${response.status})`);
  }
  return body;
}

async function load() {
  const current = ++requestNumber;
  const status = $("#status");
  status.className = "";
  status.textContent = "Загрузка…";
  const params = new URLSearchParams(new FormData($("#period")));
  const reportContent = document.querySelectorAll("[data-report-content]");
  reportContent.forEach((node) => node.classList.add("report-unavailable"));
  try {
    const data = await request(`/api/report?${params}`);
    if (current !== requestNumber) return; // a newer request superseded this one
    render(data);
    status.textContent = "";
    reportContent.forEach((node) => node.classList.remove("report-unavailable"));
  } catch (error) {
    if (current !== requestNumber) return;
    status.className = "error";
    status.textContent = error.message;
  }
}

async function refreshMeta() {
  meta = await request("/api/meta");
  const period = $("#period");
  period.elements.start.value = meta.default_start;
  period.elements.end.value = meta.default_end;
}

function showTab(name) {
  document.querySelectorAll(".tab").forEach((t) => (t.hidden = t.id !== name));
  document.querySelectorAll("#tabs button").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === name));
}

async function submitOperation(event) {
  event.preventDefault();
  const form = event.target;
  const body = Object.fromEntries(new FormData(form));
  for (const key of ["product_id", "marketplace_id", "quantity"]) {
    if (key in body) body[key] = Number(body[key]);
  }
  const message = form.querySelector(".message");
  const button = form.querySelector("button");
  message.className = "message";
  message.textContent = "Сохранение…";
  button.disabled = true;
  try {
    await request(form.dataset.url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (error) {
    message.className = "message error";
    message.textContent = error.message;
    return;
  } finally {
    button.disabled = false;
  }
  message.className = "message success";
  message.textContent = "Операция сохранена. Показатели пересчитаны.";
  // Widen the period if the new operation falls outside it, so it is visible.
  const period = $("#period").elements;
  if (body.date < period.start.value) period.start.value = body.date;
  if (body.date > period.end.value) period.end.value = body.date;
  await load();
}

async function init() {
  $("#tabs").addEventListener("click", (e) => e.target.dataset.tab && showTab(e.target.dataset.tab));
  $("#period").addEventListener("submit", (e) => { e.preventDefault(); load(); });
  $("#reset").addEventListener("click", () => refreshMeta().then(load));
  document.querySelectorAll("form.op").forEach((f) => f.addEventListener("submit", submitOperation));
  if (location.hash) showTab(location.hash.slice(1));
  try {
    await refreshMeta();
  } catch (error) {
    $("#status").className = "error";
    $("#status").textContent = error.message;
    return;
  }
  for (const [name, list] of [["product_id", meta.products], ["marketplace_id", meta.marketplaces]]) {
    document.querySelectorAll(`select[name=${name}]`).forEach((select) =>
      select.replaceChildren(...list.map((item) => el("option", { value: item.id }, item.name))));
  }
  await load();
}

init();
