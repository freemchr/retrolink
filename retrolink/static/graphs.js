"use strict";
/* The Overview page's graphs, drawn with blocks: Top Machines, Daily Usage and Storage Gauge */

const graphs = { days: null, spaces: null, asked: 0, period: "7", picked: "" };

/* These change slowly, and a sleeping NAS can take seconds to answer. So they are asked for once a minute, apart from the rest */
async function loadGraphs() {
  if (Date.now() - graphs.asked < 60000) return;
  graphs.asked = Date.now();
  const got = (name) => (answer) => { graphs[name] = answer; if (signedIn && where()[0] === "overview") draw(); };
  await Promise.allSettled([call("usage").then(got("days")), call("storage").then(got("spaces"))]);
}

const dayName = (day, options = { weekday: "short", day: "numeric", month: "short" }) => new Date(`${day}T12:00:00`).toLocaleDateString([], options);

function topMachines() {
  const periods = [["7", "7 Days"], ["30", "30 Days"], ["365", "Year"]], ranks = ["1ST", "2ND", "3RD", "4TH", "5TH"];
  const known = new Map(live.devices.map((device) => [device.key, device]));
  const list = (graphs.days?.top[graphs.period] || []).filter(([key]) => known.has(key));
  const tabs = el("div", { class: "tabs" }, periods.map(([id, title]) => {
    const tab = el("button", { type: "button", onclick: () => { graphs.period = id; draw(); } }, title);
    tab.setAttribute("aria-pressed", String(graphs.period === id));
    return tab;
  }));
  return card("clients", "Top Machines", tabs, list.length ? el("ol", { class: "scores" }, list.map(([key, bytes], at) => {
    const device = known.get(key);
    return el("li", {}, el("b", { class: `rank r${at + 1}` }, ranks[at]), picture(looksLike(device), device.kind === "windows" ? "oldwindows" : undefined),
      el("div", {}, el("span", { class: "who" }, el("span", {}, deviceName(device)), el("span", { class: "mono" }, size(bytes))), meter(bytes / list[0][1], true)));
  })) : el("p", { class: "soft" }, graphs.days ? "No scores yet. Open or copy some files on one of your machines." : "Loading..."),
  el("p", { class: "soft small" }, "By data moved. Macs on AppleTalk and consoles on UDPFS can't be counted."));
}

function dailyUsage() {
  if (!graphs.days) return card("clock", "Daily Usage", el("p", { class: "soft" }, "Loading..."));
  const WEEKS = 18, CELL = 13, LEFT = 26, TOP = 14, found = new Map(graphs.days.days.map(([day, ...rest]) => [day, rest]));
  const most = Math.max(1, ...graphs.days.days.map(([, bytes]) => bytes)), level = (bytes) => bytes ? Math.max(1, Math.min(4, Math.ceil(4 * Math.sqrt(bytes / most)))) : 0;
  const [year, month, date] = graphs.days.today.split("-").map(Number), day = new Date(Date.UTC(year, month - 1, date));
  const row = (day.getUTCDay() + 6) % 7, at = (back) => new Date(day.getTime() - back * 86400000).toISOString().slice(0, 10);
  const tell = (name) => {
    const [bytes, who, count] = found.get(name) || [0, [], 0];
    return `${name === graphs.days.today ? "Today" : dayName(name)}: ${bytes ? size(bytes) : "nothing"}${who.length ? `, ${who.join(", ")}${count > who.length ? ` and ${count - who.length} more` : ""}` : ""}`;
  };
  const words = el("p", { class: "mono told" }, tell(graphs.picked || graphs.days.today)), parts = [];
  ["Mon", "Wed", "Fri"].forEach((name, n) => parts.push(svg("text", { x: 0, y: TOP + n * 2 * CELL + 9 }, name)));
  const months = [];
  for (let back = (WEEKS - 1) * 7 + row; back >= 0; back--) {
    const name = at(back), place = (WEEKS - 1) * 7 + row - back, column = Math.floor(place / 7), x = LEFT + column * CELL;
    if (place % 7 === 0 && name.slice(0, 7) !== months.at(-1)?.[1]) months.push([column, name.slice(0, 7), x, dayName(name, { month: "short" })]);
    const cell = svg("rect", { x, y: TOP + place % 7 * CELL, width: CELL - 2, height: CELL - 2, class: `day l${level(found.get(name)?.[0] || 0)}${back ? "" : " today"}` }, svg("title", {}, tell(name)));
    cell.addEventListener("click", () => { graphs.picked = name; words.textContent = tell(name); });
    parts.push(cell);
  }
  /* A month with too little room for its name goes without */
  months.forEach(([column, , x, title], n) => { if ((months[n + 1]?.[0] ?? WEEKS) - column > 1) parts.push(svg("text", { x, y: 9 }, title)); });
  const active = graphs.days.days.filter(([name, bytes]) => bytes && name >= at((WEEKS - 1) * 7 + row)).length;
  return card("clock", "Daily Usage", svg("svg", { class: "calendar", viewBox: `0 0 ${LEFT + WEEKS * CELL} ${TOP + 7 * CELL}`, role: "img", "aria-label": `Files were used on ${plural(active, "day")} in the last four months. ${tell(graphs.days.today)}.` }, ...parts),
    words, el("p", { class: "shades small soft" }, "Less", ...[0, 1, 2, 3, 4].map((n) => el("i", { class: `l${n}` })), "More"));
}

/* Half a dial made of blocks */
function dial(part) {
  const BLOCKS = 21, lit = Math.max(1, Math.round(part * BLOCKS)), shapes = [];
  for (let n = 0; n < BLOCKS; n++) {
    const angle = Math.PI * (1 - n / (BLOCKS - 1)), place = (n + .5) / BLOCKS, colour = place > .9 ? "red" : place > .75 ? "amber" : "on";
    for (const far of [52, 60]) shapes.push(svg("rect", { x: Math.round(70 + far * Math.cos(angle)) - 3, y: Math.round(66 - far * Math.sin(angle)) - 3, width: 6, height: 6, class: `${colour}${n < lit ? "" : " off"}` }));
  }
  return svg("svg", { viewBox: "0 0 140 72", class: "dial", "shape-rendering": "crispEdges", "aria-hidden": "true" }, ...shapes, svg("text", { x: 70, y: 64, "text-anchor": "middle" }, `${Math.round(part * 100)}%`));
}

function storageGauge() {
  const places = data.disk ? [["This Server", data.disk.total, data.disk.free]] : [];
  for (const one of graphs.spaces?.connections || []) if (one.space?.total) places.push([one.kind === "nas" ? nasName(one.name) : one.name, one.space.total, one.space.free]);
  const box = card("storage", "Storage Gauge", el("div", { class: "dials" }, places.map(([name, total, free]) => el("div", {}, dial(1 - free / total), el("strong", {}, name),
    el("span", { class: free / total < .1 ? "small amber" : "small soft" }, `${size(free)} free of ${size(total)}`)))));
  if (!places.length) box.append(el("p", { class: "soft" }, "No storage found."));
  else if (!graphs.spaces && data.nas.length) box.append(el("p", { class: "soft small" }, "Asking the NAS..."));
  return box;
}
