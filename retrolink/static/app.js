"use strict";

const main = document.getElementById("main");
const top_ = document.getElementById("top");
const jobBox = document.getElementById("job");
let polling = false;
let signedIn = false;
let data = null;       // what is installed and how it is set up
let live = null;       // measurements, refreshed every few seconds
let systems = {};
let reachable = true;
let store = null;      // drives, volumes and space, for Storage and Shares
const more = {};       // details of the Network, Logs and Settings pages
let files = null;      // files devices used lately, for Shares

async function call(method, params = {}) {
  let response, answer;
  try {
    response = await fetch("/api", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ method, params }),
    });
    answer = await response.json();
  } catch {
    throw new Error("Can't reach RetroLink. Is the server on?");
  }
  if (answer.signed_out) showLogin();
  if (answer.error) throw new Error(answer.error);
  return answer.result;
}

/* Builds an element. Text is always set as text, never as HTML. */
function el(tag, options = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(options)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "style") Object.assign(node.style, value);
    else if (key === "for") node.htmlFor = value;
    else if (key.startsWith("aria-")) node.setAttribute(key, value);
    else node[key] = value;
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== ""));
  return node;
}

function button(text, action, style = "") {
  return el("button", { type: "button", class: style, onclick: (event) => attempt(event.currentTarget, action) }, text);
}

async function attempt(control, action) {
  control.disabled = true;
  try {
    await action();
  } catch (error) {
    if (!signedIn) return;
    showJob({ title: "That didn't work", status: "failed", error: error.message, log: "" });
  } finally {
    control.disabled = false;
  }
}

/* -- sign in ---------------------------------------------------------------- */

const brand = () => el("div", { class: "brand" }, el("img", { src: "/logo.svg", alt: "RetroLink", width: 390, height: 61 }));

function showLogin() {
  signedIn = false;
  document.title = "Sign in – RetroLink";
  document.body.classList.add("signed-out");
  jobBox.hidden = true;
  document.body.classList.remove("busy");
  const password = el("input", { type: "password", id: "password", autocomplete: "current-password", placeholder: "Password", required: true });
  const user = el("input", { type: "text", id: "user", autocomplete: "username", autocapitalize: "none", spellcheck: false, placeholder: "User name", required: true });
  const eye = el("button", { type: "button", class: "eye", onclick: () => {
    const hidden = password.type === "password";
    password.type = hidden ? "text" : "password";
    eye.setAttribute("aria-label", hidden ? "Hide password" : "Show password");
  } }, icon("eye"));
  eye.setAttribute("aria-label", "Show password");
  const remember = el("input", { type: "checkbox", id: "remember" });
  const error = el("p", { class: "error" });
  error.setAttribute("role", "alert");
  const submit = el("button", {}, "Sign in");
  const form = el("form", {
    onsubmit: async (event) => {
      event.preventDefault();
      error.textContent = "";
      submit.disabled = true;
      try {
        await call("login", { user: user.value, password: password.value, remember: remember.checked });
        await begin();
      } catch (problem) {
        error.textContent = problem.message;
        password.select();
      } finally {
        submit.disabled = false;
      }
    },
  }, el("div", {}, el("label", { for: "user" }, "User name"), el("div", { class: "secret" }, icon("clients"), user)),
    el("div", {}, el("label", { for: "password" }, "Password"), el("div", { class: "secret" }, icon("lock"), password, eye)),
    el("label", { class: "check", for: "remember" }, remember, "Remember me for 30 days"), error, submit);
  main.replaceChildren(el("div", { class: "welcome" },
    el("div", { class: "login" }, brand(), form)));
  user.focus();
}

/* -- helpers ---------------------------------------------------------------- */

const size = (bytes) => bytes >= 1e12 ? `${(bytes / 1e12).toFixed(1)} TB` : bytes >= 1e9 ? `${(bytes / 1e9).toFixed(bytes < 1e10 ? 1 : 0)} GB` : bytes >= 1e6 || !bytes ? `${Math.round(bytes / 1e6)} MB` : `${Math.ceil(bytes / 1e3)} KB`;
const speed = (rate) => rate >= 1e6 ? `${(rate / 1e6).toFixed(1)} MB/s` : `${Math.round(rate / 1e3)} KB/s`;
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
/* The short name only matters when there is more than one */
const nasName = (name) => data.nas.length > 1 ? `NAS ${name}` : "NAS";
const capital = (text) => text[0].toUpperCase() + text.slice(1);
const clock = (time) => new Date(time * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });

function duration(seconds) {
  const days = Math.floor(seconds / 86400), hours = Math.floor(seconds / 3600) % 24, minutes = Math.floor(seconds / 60) % 60;
  return days ? `${days}d ${hours}h` : hours ? `${hours}h ${minutes}m` : `${minutes}m`;
}

function when(time) {
  const ago = Date.now() / 1000 - time;
  if (ago < 90) return "just now";
  if (ago < 3600) return `${Math.round(ago / 60)} min ago`;
  if (ago < 86400) return `${plural(Math.round(ago / 3600), "hour")} ago`;
  return new Date(time * 1000).toLocaleDateString();
}

const loading = () => el("span", { class: "loading", role: "status", "aria-label": "Loading" });
const card = (name, title, ...content) => el("section", { class: "card" }, el("h2", {}, icon(name), title), ...content);
const bar = (part, style = "") => el("div", { class: `bar ${style}` }, el("div", { style: { width: `${Math.max(0, Math.min(100, part * 100))}%` } }));
const table = (headings, rows, style = "") => el("table", { class: style }, el("thead", {}, el("tr", {}, headings.map((text) => el("th", { scope: "col" }, text)))), el("tbody", {}, rows));
const cells = (...content) => content.map((item) => item instanceof HTMLTableCellElement ? item : el("td", {}, item));
const pill = (status, text = capital(status)) => el("span", { class: `pill ${status.replace(" ", "-")}` }, text);

/* A switch that says what it is for to screen readers */
function toggle(on, label, action, locked = false) {
  const node = el("button", { type: "button", class: "switch", disabled: locked, title: label, onclick: (event) => attempt(event.currentTarget, action) });
  node.setAttribute("role", "switch");
  node.setAttribute("aria-checked", String(on));
  node.setAttribute("aria-label", label);
  return node;
}

const statusOf = (service) => service.installed ? live.statuses[service.id] || service.status : "not installed";
const installed = () => data.services.filter((service) => service.installed);

/* -- overview --------------------------------------------------------------- */

/* Services on the overview, sorted by what they are doing. The buttons show one group */
let overviewTab = "all";
function overviewServices() {
  const groups = [["running", "Running", (service) => statusOf(service) === "running"], ["off", "Not Running", (service) => service.installed && statusOf(service) !== "running"], ["none", "Not Installed", (service) => !service.installed]]
    .map(([id, title, test]) => [id, title, data.services.filter(test).sort((a, b) => a.title.localeCompare(b.title))]);
  const box = el("div", {}), tabs = el("div", { class: "tabs" });
  const row = (service) => el("tr", {}, cells(el("a", { href: `#services/${service.id}` }, service.title), el("span", { class: "mono" }, service.protocol),
    service.installed ? pill(statusOf(service)) : pill("stopped", "Not Installed"), service.installed ? clientCount(service) : "–", service.installed ? serviceSwitch(service) : button("Install", () => startJob("install", { service: service.id, settings: {} }), "quiet")));
  const draw = () => {
    const shown = groups.filter(([id, , members]) => (overviewTab === "all" ? members.length : overviewTab === id));
    tabs.replaceChildren(...[["all", "All", data.services], ...groups].map(([id, title, members]) => {
      const tab = el("button", { type: "button", onclick: () => { overviewTab = id; draw(); } }, `${title} (${members.length})`);
      tab.setAttribute("aria-pressed", String(overviewTab === id));
      return tab;
    }));
    box.replaceChildren(shown.some(([, , members]) => members.length) ? table(["Name", "Protocol", "Status", "Clients", "On"], shown.flatMap(([, title, members]) => [
      ...(overviewTab === "all" ? [el("tr", { class: "group" }, el("th", { colSpan: 5, scope: "colgroup" }, `${title} (${members.length})`))] : []), ...members.map(row)])) : el("p", { class: "soft empty" }, "None."));
  };
  draw();
  const node = card("services", "Services", tabs, box);
  node.classList.add("sorted");
  return node;
}

function overviewPage() {
  const disk = data.disk;
  const running = installed().filter((service) => statusOf(service) === "running").length;
  const online = live.devices.filter((device) => device.online);
  const latest = live.activity[0];
  const problems = [
    ...installed().filter((service) => statusOf(service) === "failed").map((service) => `${service.title} has failed`),
    ...(disk ? disk.free < disk.total * 0.05 ? ["Storage is almost full"] : [] : ["The storage drive is missing"]),
    ...(data.share_password_set ? [] : ["The share password isn't set"]),
  ];
  const devices = online.length ? online : live.devices;
  const go = (name, title, ...content) => {
    const box = card(name, title, ...content);
    box.classList.add("pick");
    box.addEventListener("click", () => { location.hash = `#${name === "clients" ? "devices" : name}`; });
    return box;
  };
  return [
    el("div", { class: "tiles" },
      go("storage", "Storage", disk ? el("p", { class: "big" }, size(disk.used), ` / ${size(disk.total)}`, el("span", { class: "right" }, `${Math.round(disk.used / disk.total * 100)}%`)) : el("p", { class: "bad" }, "Drive not found"), disk ? bar(disk.used / disk.total, disk.free < disk.total * 0.1 ? "amber" : "teal") : ""),
      go("services", "Services", el("p", { class: "big count" }, el("span", { class: "good" }, `${running} Running`), el("span", {}, `/ ${installed().length} Installed`))),
      go("clients", "Connected Devices", el("p", { class: "big" }, online.length)),
      card("clock", "System Uptime", el("p", { class: "big" }, live.uptime === null ? "Unknown" : duration(live.uptime)))),
    el("div", { class: "split wide-left" }, trafficCard(), healthCard()),
    el("div", { class: "split thirds" }, topMachines(), dailyUsage(), storageGauge()),
    el("div", { class: "split" },
      overviewServices(),
      card("devices", online.length ? "Connected Retro Devices" : "Retro Devices", devices.length ? table(["Device", "Address", "Status"], devices.slice(0, 6).map((device) => el("tr", {}, cells(
        el("span", { class: "device" }, picture(looksLike(device), device.kind === "windows" ? "oldwindows" : undefined), el("a", { href: "#devices" }, deviceName(device))), el("span", { class: "mono" }, device.ip || "No IP address"), deviceStatus(device))))) : el("p", { class: "soft" }, "No device has connected yet."))),
    el("section", { class: "card strip" }, el("h2", {}, icon("logs"), "Recent Activity"),
      latest ? el("p", { class: "mono" }, `${clock(latest.time)}   ${latest.text}`) : el("p", { class: "soft" }, "Nothing yet"),
      el("p", { class: problems.length ? "dot amber" : "dot good" }, problems[0] || "All systems operational")),
  ];
}

const UNCOUNTED = { syncthing: "Its page lists each device", tnfs: "FujiNet mostly uses UDP, which has no connections to count", udpfs: "This protocol has no connections to count" };
const clientCount = (service) => UNCOUNTED[service.id] ? el("span", { class: "soft", title: UNCOUNTED[service.id] }, "–") : String(live.clients[service.id] || 0);
const deviceName = (device) => device.name || device.host || device.ip || device.key;
/* Only Windows before Vista is recognised as "windows", so that is an old PC */
const looksLike = (device) => device.kind === "windows" && device.system ? "dos" : device.kind;
const deviceIs = (device) => device.system || (device.kind === "other" ? "" : KINDS[device.kind]);
const deviceStatus = (device) => device.online ? el("span", { class: "dot good" }, "Online") : el("span", { class: "dot off" }, device.seen ? `Seen ${when(device.seen)}` : "Never connected");

/* A level meter made of blocks, like the graph next to it. The last blocks turn amber and red */
function meter(part, calm = false) {
  const blocks = 24, lit = part > 0 ? Math.max(1, Math.min(blocks, Math.round(part * blocks))) : 0;
  return el("div", { class: "meter", "aria-hidden": "true" }, Array.from({ length: blocks }, (_, at) => el("i", { class: at >= lit ? "" : calm ? "on" : at >= blocks * 0.9 ? "red" : at >= blocks * 0.75 ? "amber" : "on" })));
}

function healthCard() {
  const row = (name, title, value, part) => el("div", { class: "health" }, icon(name), el("div", {}, el("p", {}, title, el("span", { class: "right mono" }, value)), part === null ? "" : meter(part)));
  const memory = live.memory;
  return card("health", "System Health",
    row("cpu", "CPU", live.cpu === null ? "Measuring…" : `${live.cpu}%`, live.cpu === null ? null : live.cpu / 100),
    row("memory", "RAM", memory ? `${size(memory.used)} / ${size(memory.total)}` : "Unknown", memory ? memory.used / memory.total : null),
    row("temperature", "CPU Temperature", live.temperature === null ? "No sensor" : `${live.temperature}°C`, live.temperature === null ? null : live.temperature / 100));
}

function trafficCard() {
  const points = live.history;
  const average = (index) => points.length ? speed(points.reduce((sum, point) => sum + point[index], 0) / points.length) : "–";
  const legend = el("p", { class: "legend mono" }, el("span", { class: "sent" }, `To devices (avg ${average(1)})`), el("span", { class: "received" }, `From devices (avg ${average(2)})`));
  return card("traffic", "Network Activity", legend, points.length > 1 ? chart(points) : el("p", { class: "soft empty" }, "Measuring. The graph starts in a few seconds."));
}

/* A display made of blocks. What devices receive goes up from the middle, what they send goes down */
function chart(points) {
  const CELL = 10, COLUMNS = 66, ROWS = 9, LEFT = 74, TOP = 6, W = LEFT + COLUMNS * CELL + 6, MIDDLE = TOP + ROWS * CELL, H = MIDDLE + ROWS * CELL + 28;
  const end = points.at(-1)[0], start = Math.min(points[0][0], end - 300);
  const columns = Array.from({ length: COLUMNS }, () => [0, 0]);
  const spot = (time) => Math.min(COLUMNS - 1, Math.floor((time - start) / (end - start) * COLUMNS));
  points.forEach(([time, ...rates], at) => {
    /* Each measurement covers the time since the one before it */
    for (let column = at ? Math.min(spot(points[at - 1][0]) + 1, spot(time)) : spot(time); column <= spot(time); column++) rates.forEach((rate, way) => { columns[column][way] = Math.max(columns[column][way], rate); });
  });
  const most = Math.max(10e3, ...columns.flat());
  const unit = 10 ** Math.floor(Math.log10(most));
  const limit = [1, 2, 5, 10].map((n) => n * unit).find((n) => n >= most);
  const label = (rate) => rate === 0 ? "0" : limit >= 1e6 ? `${+(rate / 1e6).toFixed(2)} MB/s` : `${+(rate / 1e3).toFixed(1)} KB/s`;
  const block = (column, row) => `M${LEFT + column * CELL} ${MIDDLE - (row + 1) * CELL}h${CELL - 2}v${CELL - 2}h-${CELL - 2}z`;
  const paths = { off: "", sent: "", "sent peak": "", received: "", "received peak": "" };
  columns.forEach((rates, column) => {
    rates.forEach((rate, way) => {
      const tall = rate > 0 ? Math.max(1, Math.round(rate / limit * ROWS)) : 0;
      for (let row = 0; row < ROWS; row++) paths[row >= tall ? "off" : `${way ? "received" : "sent"}${row === tall - 1 ? " peak" : ""}`] += block(column, way ? -1 - row : row);
    });
  });
  const parts = Object.entries(paths).map(([name, d]) => svg("path", { class: `block ${name}`, d }));
  for (const [rate, y] of [[limit, TOP + 9], [limit / 2, MIDDLE - ROWS * CELL / 2 + 4], [0, MIDDLE + 4], [limit / 2, MIDDLE + ROWS * CELL / 2 + 4], [limit, MIDDLE + ROWS * CELL]]) parts.push(svg("text", { x: LEFT - 8, y, "text-anchor": "end" }, label(rate)));
  for (let step = 0; step <= 4; step++) parts.push(svg("text", { x: LEFT + COLUMNS * CELL * step / 4, y: H - 8, "text-anchor": step === 0 ? "start" : step === 4 ? "end" : "middle" }, clock(start + (end - start) * step / 4)));
  return svg("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Network traffic from ${clock(start)} to ${clock(end)}. Highest: ${speed(Math.max(...columns.flat()))}.` }, ...parts);
}

/* -- services --------------------------------------------------------------- */

const view = { tab: "installed", search: "" };

function servicesPage(chosen) {
  const count = installed().length;
  const wanted = data.services.find((service) => service.id === chosen);
  if (wanted && view.tab !== "all" && (view.tab === "installed") !== wanted.installed) view.tab = wanted.installed ? "installed" : "available";
  if (!count && view.tab === "installed") view.tab = "available";
  const list = el("div", {});
  const tabs = el("div", { class: "tabs" });
  const draw = () => {
    const shown = data.services.filter((service) => (view.tab === "all" || (view.tab === "installed") === service.installed)
      && `${service.name} ${service.title} ${service.summary} ${service.protocol}`.toLowerCase().includes(view.search.toLowerCase()));
    tabs.replaceChildren(...[["installed", `Installed (${count})`], ["available", `Available (${data.services.length - count})`], ["all", "All Services"]].map(([id, text]) => {
      const tab = el("button", { type: "button", onclick: () => { view.tab = id; draw(); } }, text);
      tab.setAttribute("aria-pressed", String(view.tab === id));
      return tab;
    }));
    const groups = [...new Set(shown.map((service) => service.group))];
    list.replaceChildren(shown.length ? table(["Service", "Description", "Status", "Port", "On", "Settings"], groups.flatMap((group) => {
      const members = shown.filter((service) => service.group === group);
      return [el("tr", { class: "group" }, el("th", { colSpan: 6, scope: "colgroup" }, `${group} (${members.length})`)), ...members.map((service) => serviceRow(service, service.id === chosen))];
    }), "services") : el("p", { class: "soft empty" }, view.search ? "No service matches that search." : "Every service is installed."));
  };
  draw();
  const search = el("input", { type: "search", id: "service-search", placeholder: "Search services…", value: view.search, "aria-label": "Search services", oninput: () => { view.search = search.value; draw(); } });
  const add = el("button", { type: "button", onclick: () => { view.tab = "available"; location.hash = "#services"; draw(); } }, icon("plus"), "Install Service");
  const main_ = el("div", {}, el("div", { class: "toolbar" }, tabs, el("div", { class: "search" }, icon("search"), search), add), el("section", { class: "card flush" }, list), activityCard(5));
  return el("div", { class: wanted ? "with-panel" : "whole" }, main_, wanted ? servicePanel(wanted) : "");
}

/* One switch per service. Switching on one that isn't there installs it first */
function serviceSwitch(service) {
  const on = statusOf(service) === "running";
  return toggle(on, `${service.title} on`, () => service.installed ? startJob("control", { service: service.id, action: on ? "stop" : "start" }) : startJob("install", { service: service.id, settings: {} }));
}

function serviceRow(service, chosen) {
  const status = statusOf(service);
  const port = service.ports[0].match(/^[0-9-]+\/(tcp|udp)$/) ? service.ports[0].split("/").reverse().join(" ").toUpperCase() : "None";
  const open = el("a", { class: "gear", href: `#services/${service.id}`, title: `${service.installed ? "Settings for" : "Set Up"} ${service.title}` }, icon("settings"));
  open.setAttribute("aria-label", open.title);
  const row = el("tr", { class: chosen ? "chosen" : "", onclick: (event) => { if (!event.target.closest("button, a")) location.hash = `#services/${service.id}`; } }, cells(
    el("span", { class: "device" }, serviceIcon(service.id), el("span", {}, el("a", { href: `#services/${service.id}` }, service.title), el("small", {}, service.protocol))),
    service.summary, pill(status), el("span", { class: "mono" }, port),
    serviceSwitch(service), open));
  return row;
}

function servicePanel(service) {
  const status = statusOf(service);
  const act = (action) => () => startJob("control", { service: service.id, action });
  const remove = () => {
    if (confirm(`Remove ${service.title}? Your games and saves are kept.`)) return startJob("remove", { service: service.id });
  };
  const fact = (name, value) => el("div", {}, el("dt", {}, name), el("dd", { class: "mono" }, value));
  const close = el("a", { class: "close", href: "#services" }, "Close");
  return el("aside", { class: "card panel", id: "panel", "aria-label": service.title },
    el("div", { class: "panel-head" }, serviceIcon(service.id), el("div", {}, el("h2", {}, service.title), el("p", { class: "soft" }, service.name)), pill(status)),
    service.installed ? el("div", { class: "buttons" }, status === "running" ? button("Restart", act("restart"), "quiet") : button("Start", act("start")), el("a", { class: "button quiet", href: `#logs/${service.id}` }, "Show Log")) : el("p", {}, service.summary),
    el("dl", {}, fact("Ports", service.ports.join(", ")), service.installed ? fact("Starts by Itself", status === "stopped" ? "No" : "Yes") : "", service.installed ? fact("Connected Now", clientCount(service)) : ""),
    service.installed && service.help ? [el("h3", {}, "How to Connect"), el("p", {}, service.help)] : "",
    service.id === "etherdfs" && service.installed ? dosDisk() : "", service.id === "netdrive" && service.installed ? netDisk() : "", service.id === "syncthing" && status === "running" ? syncBox() : "",
    service.insecure ? el("p", { class: "warn" }, icon("warning"), service.insecure) : "",
    el("h3", {}, service.installed ? "Settings" : "Set Up"), settingsForm(service) || el("p", { class: "soft" }, "This service has no settings."),
    el("div", { class: "buttons end" }, service.installed ? button("Remove Service", remove, "danger") : "", close));
}

function settingsForm(service) {
  const fields = service.settings.map((setting) => {
    const id = `${service.id}-${setting.key}`;
    if (setting.type === "bool" && service.installed) {     // takes effect straight away
      return { node: el("div", { class: "row proto" }, el("div", {}, el("strong", {}, setting.label), el("small", { class: "block" }, setting.help)),
        toggle(setting.value === true, setting.label, () => startJob("install", { service: service.id, settings: { [setting.key]: setting.value !== true } }))) };
    }
    if (setting.type === "bool") {
      const input = el("input", { type: "checkbox", id, checked: setting.value === true });
      return { key: setting.key, read: () => input.checked, node: el("div", {},
        el("label", { class: "check", for: id }, input, setting.label), el("p", { class: "soft" }, setting.help)) };
    }
    const input = setting.type === "text"
      ? el("input", { type: "text", id, value: setting.value, required: !setting.optional })
      : el("select", { id }, setting.choices.map((choice) => el("option", { selected: choice === setting.value }, choice)));
    return { key: setting.key, read: () => input.value.trim(), node: el("div", {},
      el("label", { for: id }, setting.label), input, el("p", { class: "soft" }, setting.help)) };
  });
  if (service.installed && !fields.length) return "";
  const submit = service.installed && !fields.some((field) => field.read) ? "" : el("button", {}, service.installed ? "Save settings" : "Install");
  return el("form", {
    onsubmit: (event) => {
      event.preventDefault();
      const settings = Object.fromEntries(fields.filter((field) => field.read).map((field) => [field.key, field.read()]));
      attempt(submit, () => startJob("install", { service: service.id, settings }));
    },
  }, ...[...fields].sort((a, b) => Boolean(a.read) - Boolean(b.read)).map((field) => field.node), submit);
}

/* -- forms ------------------------------------------------------------------ */

function field(id, label, options = {}, choices = null) {
  const input = choices
    ? el("select", { id }, choices.map(([value, text]) => el("option", { value }, text)))
    : el("input", { type: "text", id, required: true, ...options });
  return { input, node: el("div", {}, el("label", { for: id }, label), input) };
}

/* -- DOS setup disk --------------------------------------------------------- */

function netDisk() {
  const name = field("disk-name", "Name (up to 8 letters and digits)", { maxLength: 8, placeholder: "GAMES", pattern: "[A-Za-z0-9_\\-]{1,8}" });
  const bytes = field("disk-size", "Size", {}, [["32", "32 MB, for any DOS from 3.31"], ["250", "250 MB, DOS 4 and later"], ["500", "500 MB, DOS 4 and later"], ["2000", "2 GB, DOS 4 and later"], ["1440", "1.44 MB floppy"], ["720", "720 KB floppy"]]);
  const done = el("p", { class: "good" });
  const make = el("button", {}, "Make Disk");
  return el("details", { id: "net-disk" }, el("summary", {}, "Make a Disk"), el("form", { onsubmit: (event) => { event.preventDefault(); done.textContent = ""; attempt(make, async () => {
    await call("netdrive_disk", { name: name.input.value.trim(), size: bytes.input.value });
    done.textContent = `Made. On the DOS PC: netdrive connect ${data.ip}:2002 ${name.input.value.trim().toUpperCase()}.DSK D:`;
  }); } }, name.node, bytes.node, make, done));
}

/* Save sync: this server's code, devices asking to join, and what is up to date */
let syncCode = null, syncNow = null;
function syncBox() {
  const box = el("div", { class: "sync" }), code = el("div", { class: "qr" }), list = el("div", {});
  const act = (method, params) => async () => { await call(method, params); await look(); };
  const show = (now) => {
    const online = now.devices.filter((device) => device.online);
    list.replaceChildren(...[
      now.waiting.map((device) => el("div", { class: "warn" }, icon("devices"), el("div", {}, el("strong", {}, `${device.name} wants to join`), el("p", { class: "mono" }, `${device.id.slice(0, 15)}… from ${device.address.replace(/:\d+$/, "")}`), button("Approve", act("sync_add", { device: device.id, name: device.name }))))),
      el("h3", {}, "Your Devices"),
      now.devices.length ? now.devices.map((device) => el("div", { class: "row" }, el("div", {}, el("strong", {}, device.name), el("small", { class: "block soft" }, device.online ? device.done < 100 ? `Copying, ${device.done}% done` : "Up to date" : device.seen ? `Last seen ${when(Date.parse(device.seen) / 1000)}` : "Not connected yet")), pill(device.online ? "running" : "stopped", device.online ? "Online" : "Offline"),
        button("Remove", async () => { if (confirm(`Stop syncing with ${device.name}? Saves stay on both.`)) await act("sync_remove", { device: device.id })(); }, "quiet"))) : el("p", { class: "soft" }, "None yet. A device that adds this server's code appears here for you to approve."),
      el("h3", {}, "Folders"),
      now.folders.length ? now.folders.map((folder) => el("div", { class: "row" }, el("div", {}, el("strong", {}, folder.name), el("small", { class: `block ${folder.problem ? "bad" : "soft"}` }, folder.problem || `${folder.files} ${folder.files === 1 ? "file" : "files"}${folder.files ? `, ${size(folder.bytes)}` : ""}`)), pill(folder.problem ? "failed" : folder.missing && online.length ? "starting" : "running", folder.problem ? "Problem" : folder.state === "scanning" ? "Checking" : folder.missing ? online.length ? "Copying" : "Waiting" : "Up to Date"))) : el("p", { class: "soft" }, "Nothing is chosen. Turn on a folder in the settings below."),
    ].flat());
    if (!code.firstChild) code.append(el("p", {}, "This server's code:"), copyable(now.id));
  };
  const paint = async () => {
    syncCode ||= await call("sync_code");
    const image = await createImageBitmap(new Blob([Uint8Array.from(atob(syncCode), (letter) => letter.charCodeAt(0))], { type: "image/png" }));
    const canvas = el("canvas", { width: image.width, height: image.height });
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "QR code of this server's Syncthing ID");
    canvas.getContext("2d").drawImage(image, 0, 0);
    code.append(canvas);
  };
  const look = async () => {
    syncNow = await call("sync_status");
    show(syncNow);
  };
  const id = field("sync-id", "Its device ID", { autocomplete: "off", autocapitalize: "characters", required: true }), name = field("sync-name", "Name", { maxLength: 40, placeholder: "Steam Deck", required: true });
  const submit = el("button", {}, "Add Device");
  const form = el("details", { id: "sync-form" }, el("summary", {}, "Add a Device by Its ID"), el("form", { onsubmit: (event) => { event.preventDefault(); attempt(submit, async () => { await act("sync_add", { device: id.input.value, name: name.input.value })(); id.input.value = name.input.value = ""; }); } }, id.node, name.node, submit));
  box.append(code, list, form);
  if (syncNow) show(syncNow); else list.append(loading());
  const watch = async () => {
    try { await look(); if (!code.querySelector("canvas")) await paint(); } catch (error) { list.replaceChildren(el("p", { class: "soft" }, error.message)); }
    setTimeout(() => { if (box.isConnected) watch(); }, 5000);
  };
  watch();
  return box;
}

function dosDisk() {
  const box = el("div", {});
  const fill = async () => {
    const cards = await call("dos_cards");
    const card = field("dos-card", "Network card in the DOS PC", {}, cards.map(({ id, name }) => [id, name]));
    const drive = field("dos-drive", "Drive letter to use", {}, [..."FGHIJKLMNOPQRSTUVWXYZDE"].map((letter) => [letter, `${letter}:`]));
    const size = field("dos-size", "Floppy disk", {}, [["1440", "3.5 inch, 1.44 MB"], ["720", "3.5 inch, 720 KB"], ["1200", "5.25 inch, 1.2 MB"], ["360", "5.25 inch, 360 KB"]]);
    const irq = field("dos-irq", "Card IRQ", { value: "10" });
    const io = field("dos-io", "Card I/O address", { value: "0x300" });
    const isa = el("div", {}, irq.node, io.node, el("p", { class: "soft" }, "These are set with jumpers or the card's own setup program."));
    const update = () => { isa.hidden = !cards.find(({ id }) => id === card.input.value).asks; };
    card.input.addEventListener("change", update);
    update();
    const save = async () => {
      const data = await call("dos_disk", { card: card.input.value, drive: drive.input.value, size: size.input.value, irq: irq.input.value.trim(), io: io.input.value.trim() });
      const url = URL.createObjectURL(new Blob([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))]));
      el("a", { href: url, download: "retrolink.img" }).click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    };
    box.replaceChildren(el("form", { onsubmit: (event) => event.preventDefault() }, card.node, isa, drive.node, size.node, button("Download Disk Image", save),
      el("p", { class: "soft" }, "Write it to a floppy, or use it in a floppy emulator such as a Gotek. On the DOS PC, type A: and then CONNECT. Type INSTALL to keep it on the hard disk.")));
  };
  return el("details", { id: "dos-disk", ontoggle: (event) => { if (event.target.open && !box.firstChild) attempt(event.target, fill); } },
    el("summary", {}, "Make a Setup Disk for a DOS PC"), box);
}

/* -- another NAS ------------------------------------------------------------ */

function nasRow(nas) {
  const used = nas.folders.filter((folder) => folder.system);
  const choices = Object.entries(systems).sort((a, b) => a[1].localeCompare(b[1]));
  const folderRow = (folder, index) => {
    const id = `nas-${nas.name}-${index}`;
    const select = el("select", { id }, el("option", { value: "" }, "Not used"), choices.map(([value, text]) => el("option", { value, selected: value === folder.system }, text)));
    select.addEventListener("change", () => attempt(select, async () => {
      await call("nas_assign", { name: nas.name, folder: folder.folder, system: select.value });
      await refresh();
    }));
    return el("div", { class: "row" }, el("label", { for: id }, folder.folder || nas.share, el("span", { class: "soft" }, ` (${folder.items} ${folder.items === 1 ? "item" : "items"})`)), select);
  };
  const access = () => {
    if (nas.writable || confirm(`Let devices change and delete files on ${nasName(nas.name)}?`)) return startJob("nas_change", { name: nas.name, writable: !nas.writable });
  };
  const remove = () => {
    if (confirm(`Disconnect ${nasName(nas.name)}? Nothing on it is changed.`)) return startJob("nas_remove", { name: nas.name });
  };
  return el("div", {},
    el("div", { class: "row nas" }, pixels("nas"),
      el("div", {}, el("h3", {}, nasName(nas.name)), el("p", { class: "soft" }, `${nas.share} on ${nas.host}, ${nas.writable ? "devices can change files" : "read-only"}`)),
      pill(nas.connected ? "running" : "stopped", nas.connected ? "Connected" : "Connects when used")),
    el("p", {}, used.length ? `Using ${used.length} of ${nas.folders.length} folders. On your devices, open a system's folder and look for '${nas.name}'.` : "No games folders recognised yet. Choose what each folder holds below."),
    el("details", { id: `nas-${nas.name}` }, el("summary", {}, "Choose Folders"), el("div", {},
      nas.folders.map(folderRow),
      el("div", { class: "buttons" }, button("Look for New Folders", () => startJob("nas_refresh", { name: nas.name }), "quiet"), button(nas.writable ? "Make Read-only" : "Let Devices Change Files", access, "quiet"), button("Disconnect", remove, "danger")))));
}

function nasConnect() {
  const host = field("nas-host", "NAS address", { placeholder: "192.168.1.10" });
  const user = field("nas-user", "User name on the NAS", { autocomplete: "off" });
  const password = field("nas-password", "Password on the NAS", { type: "password", autocomplete: "off" });
  const found = el("div", { class: "buttons" });
  const second = el("div", {});
  const taken = new Set(data.nas.map((nas) => nas.name));
  let name = "nas";
  const search = async () => {
    found.replaceChildren(el("p", { class: "soft" }, "Looking…"));
    const list = await call("nas_find");
    found.replaceChildren(...(list.length ? list.map((nas) => button(`${nas.name} (${nas.host})`, async () => {
      host.input.value = nas.host;
      name = nas.name.toLowerCase().replace(/[^a-z0-9]/g, "").replace(/^[0-9]+/, "").slice(0, 8) || name;
      user.input.focus();
    }, "quiet")) : [el("p", { class: "soft" }, "None found. Type its address instead.")]));
  };
  const login = () => ({ host: host.input.value.trim(), user: user.input.value.trim(), password: password.input.value });
  const next = el("button", {}, "Show Shared Folders");
  const chooseShare = (shares) => {
    let free = name;
    for (let number = 2; taken.has(free); number++) free = name.slice(0, 7) + number;
    const share = field("nas-share", "Shared folder with your games", {}, shares.map((item) => [item, item]));
    const likely = shares.find((item) => /game|rom|retro|emu/i.test(item));
    if (likely) share.input.value = likely;
    const short = field("nas-name", "Short name to show on your devices", { value: free, maxLength: 8 });
    const writable = el("input", { type: "checkbox", id: "nas-writable" });
    second.replaceChildren(el("form", { onsubmit: (event) => event.preventDefault() }, share.node, short.node,
      el("div", {}, el("label", { class: "check", for: "nas-writable" }, writable, "Let devices change files on the NAS"),
        el("p", { class: "soft" }, "Leave this off to protect your collection. Saves are kept on RetroLink either way.")),
      button("Connect", () => startJob("nas_add", { ...login(), name: short.input.value.trim(), share: share.input.value, writable: writable.checked }))));
    share.input.focus();
  };
  const form = el("form", {
    onsubmit: (event) => {
      event.preventDefault();
      attempt(next, async () => {
        showJob(await call("nas_shares", login()));
        const job = await finishJob();
        if (job.status === "done") { closeJob(); chooseShare(job.result); }
      });
    },
  }, el("div", {}, button("Find It for Me", search, "quiet"), found), host.node, user.node, password.node,
  el("p", { class: "soft" }, "Tip: make a user on the NAS just for RetroLink, with read-only access to your games."), next);
  return el("details", { id: "nas-connect", class: "wide" }, el("summary", {}, "Connect a NAS"), el("div", {}, form, second));
}

/* -- devices ---------------------------------------------------------------- */

const KINDS = { other: "Something else", mac: "Classic Mac", atari: "Atari ST", amiga: "Amiga", commodore: "Commodore or MEGA65", spectrum: "ZX Spectrum", dos: "DOS PC", windows: "Windows PC", mister: "MiSTer or other FPGA", playstation: "PlayStation", xbox: "Xbox", handheld: "Handheld", modern: "Modern Computer" };
const ACTIVE = 20000;       // bytes per second that count as a transfer

const heading = (name, title, text, action = "") => el("div", { class: "heading" }, icon(name), el("h2", {}, title), text ? el("p", {}, text) : "", action);
const link = (text, href, name = "plus") => el("a", { class: "button", href }, icon(name), text);
/* A path that may wrap after its slashes */
const path = (text) => el("span", { class: "mono" }, text.split(/(?<=\/)/).flatMap((part) => [part, el("wbr")]));
const chip = (text) => el("span", { class: "chip" }, text);
const tile = (name, title, ...value) => el("section", { class: "card tile" }, icon(name), el("div", {}, el("h3", {}, title), el("p", { class: "big" }, ...value)));
const protocols = (ids) => ids.map((id) => chip(data.services.find((service) => service.id === id)?.protocol || id));

/* -- setup guide ------------------------------------------------------------ */

const wholeShare = () => (data.shares.find((share) => share.smb && !share.folder) || { id: "" }).id;
const shareFor = (id) => data.machine_folders[id] ? id : wholeShare();
/* Which drawing stands for each machine, where its kind of device says too little */
const DRAWINGS = { windows: "modern", oldwindows: "oldwindows", gamecube: "gamecube", sidecart: "sidecart", fujinet: "spectrum", ps2: "ps2", ps3: "ps3", xbox360: "xbox360", bbs: "terminal", dialup: "dreamcast", oldweb: "browser" };
const MACHINES = {
  mac: ["Classic Mac", "System 7 to Mac OS X", "mac", "netatalk", () => [el("p", {}, `In the Chooser, click AppleShare and pick ${data.hostname}${data.machine_folders.mac ? ", then 'mac'" : ""}. In Mac OS X, use Go → Connect to Server:`), copyable(`afp://${data.ip}`)]],
  dos: ["DOS PC", "Appears as drive F:", "dos", "etherdfs", () => [link("Make the Setup Disk", "#services/etherdfs"), data.machine_folders.dos ? "Type CONNECT on the DOS PC. Your games are in F:\\GAMES." : "Then start it on the DOS PC by typing CONNECT."]],
  windows: ["Modern Computer", "Windows 10 and 11, macOS, Linux", "windows", "samba", () => ["Open this in File Explorer:", copyable(`\\\\${data.ip}\\${shareFor("windows")}`)]],
  oldwindows: ["Old Windows", "Windows 95 to XP", "dos", "samba", () => ["Turns on the old SMB1 protocol. Open Network Neighborhood, or run:", copyable(`\\\\${data.hostname}\\${shareFor("oldwindows")}`)]],
  xbox: ["Original Xbox", "With XBMC or another dashboard", "xbox", "samba", () => ["In XBMC, add a source of type Windows Network (SMB) and enter:", copyable(`smb://${data.user}@${data.ip}/${shareFor("xbox")}/`)]],
  gamecube: ["GameCube & Wii", "Swiss, or the GX emulators", "other", "samba", () => ["In the SMB settings of Swiss or a GX emulator:", copyable(data.ip), `Share: ${shareFor("gamecube")}. User: ${data.user}.`]],
  amiga: ["Amiga", "With a network card and TCP/IP", "amiga", "samba", () => ["With smbfs, type in a Shell:", copyable(`smbfs USER ${data.user} PASSWORD your-password VOLUME Retro SERVICE //${data.ip}/${shareFor("amiga")}`)]],
  mister: ["MiSTer FPGA", "Reads games over the network", "mister", "samba", () => ["In cifs_mount.ini on the MiSTer, set your PASSWORD and:", copyable(`SERVER="${data.ip}" SHARE="mister" USERNAME="${data.user}"`)]],
  other: ["Atari ST and Others", "Anything with FTP or a web browser", "atari", "ftp", () => ["Connect an FTP program to:", copyable(data.ip)]],
  sidecart: ["SidecarTridge", "Atari ST cartridge", "atari", "webfiles", () => [el("p", {}, "In the ROM Emulator app, press S, enter this and type save:"), copyable(`put_str HTTPS_CATALOG http://${data.ip}/sidecart/roms.csv`), button("Open the Cartridge Folder", () => { place.path = "roms/atari/st/cart"; location.hash = "#files"; }, "quiet")]],
  fujinet: ["FujiNet, ZX Spectrum", "Atari 8-bit, C64, Apple II, CoCo", "commodore", "tnfs", () => ["Add this to the FujiNet host list, or mount it on a Spectranet:", copyable(data.ip)]],
  ps2: ["PlayStation 2", "OPL or Neutrino", "playstation", "udpfs"],
  ps3: ["PlayStation 3", "webMAN MOD", "playstation", "ps3netsrv"],
  xbox360: ["Xbox 360", "NetISO plugin", "xbox", "netiso"],
  sync: ["Save Sync", "Same saves on every device", "handheld", "syncthing", () => [el("p", {}, "Carry on playing on a handheld, phone, PC or MiSTer."), link("Add a Device", "#services/syncthing")]],
  bbs: ["Terminal & WiFi Modem", "Call RetroLink like a BBS", "commodore", "bbs", () => ["In a terminal program, dial this to look through your files:", copyable(`ATDT${data.ip}:23`)]],
  dialup: ["Dial-Up & Dreamcast", "Serial cable or USB modem", "other", "dialup", () => ["Dial any phone number to go online, or a BBS by its address:", copyable("ATDTbbs.example.com:23")]],
  oldweb: ["Old Web Browser", "Opens today's websites", "windows", "oldweb", () => ["Set the browser's HTTP proxy to this, port 8080:", copyable(data.ip)]],
};
const picked = new Set(), leaving = new Set();
/* What each machine needs, as in engine.py */
const OLD_SMB = ["oldwindows", "xbox", "gamecube", "amiga"];
const NEEDS = { other: ["ftp", "webfiles"], oldweb: ["oldweb", "clock"] };

/* The machines that are set up */
const readyMachines = () => Object.entries(MACHINES).filter(([id, machine]) => service(machine[3]) && (!OLD_SMB.includes(id) || service("samba").settings.some((setting) => setting.key === "legacy" && setting.value)) && (id !== "mister" || data.shares.some((share) => share.id === "mister")));

/* Which share each of them opens */
function usersOf(item) {
  const opens = (id) => {
    if (id === "dos") return "#dos";
    if (data.machine_folders[id]) return id;
    if (["mister", "ps2", "ps3", "xbox360"].includes(id)) return id;
    return id === "sync" || id === "dialup" || id === "oldweb" ? "" : ["samba"].includes(MACHINES[id][3]) ? wholeShare() : "retrolink";
  };
  return readyMachines().filter(([id]) => opens(id) === (item.isDos ? "#dos" : item.key)).map(([, [title]]) => title);
}

/* Lets one kind of machine open in a folder of its own */
function chooseFolder(id, title) {
  const own = data.machine_folders[id], box = el("dialog", { class: "card" });
  let chosen = "", list = [...(own?.folders || [])];
  const rows = el("div", { class: "chosen-folders" }), add = el("button", { type: "button", class: "quiet" }, "Add This Folder"), save = el("button", { type: "button" }, "Save");
  const writable = el("input", { type: "checkbox", id: "own-writable", checked: Boolean(own?.writable) }), note = el("p", { class: "soft" });
  const nasOf = (path_) => data.nas.find((item) => `${path_}/`.startsWith(`nas/${item.name}/`));
  const show = () => {
    rows.replaceChildren(...(list.length ? list.map((path_) => el("div", { class: "row" }, el("span", { class: "mono" }, path_), button("Remove", () => { list = list.filter((item) => item !== path_); show(); }, "quiet small"))) : [el("p", { class: "soft" }, "None yet. Click a folder below, then add it.")]));
    add.textContent = chosen ? `Add ${chosen.split("/").pop()}` : "Add This Folder";
    add.disabled = !chosen || list.includes(chosen);
    save.disabled = !list.length;
    note.textContent = list.some((path_) => nasOf(path_) && !nasOf(path_).writable) ? "Your NAS is read-only, so files on it can't be changed either way." : "";
  };
  const pick = (path_) => { chosen = path_; tree.mark(path_); show(); };
  const tree = folderTree(pick);
  const send = async (folders) => { box.close(); await startJob("machine_folder", { machine: id, folders, writable: writable.checked }); };
  add.addEventListener("click", () => { list.push(chosen); show(); });
  save.addEventListener("click", (event) => attempt(event.currentTarget, () => send(list)));
  box.append(el("h2", {}, icon("shares"), `Folders for ${title}`),
    el("p", {}, id === "dos" ? "Shown as F:\\GAMES on your DOS PCs, next to what is there already." : `Makes a share called '${id}'. One folder opens directly, and several appear side by side.`),
    rows, el("p", { class: "soft" }, data.nas.length ? "Your NAS is in 'nas', extra drives are in 'drives', and everything else is on this server." : "Extra drives are in 'drives', and everything else is on this server."),
    tree.box, el("div", { class: "buttons" }, add), note,
    id === "dos" ? "" : el("label", { class: "check", for: "own-writable" }, writable, "Let it change files in these folders"),
    el("div", { class: "buttons end" }, save, own ? button(id === "dos" ? "Remove All" : "Back to Everything", () => send([]), "quiet") : "", button("Cancel", () => box.close(), "quiet")));
  box.setAttribute("aria-label", `Folders for ${title}`);
  box.addEventListener("close", () => box.remove());
  window.addEventListener("hashchange", () => box.close(), { once: true });
  document.body.append(box);
  box.showModal();
  pick(data.nas.length ? `nas/${data.nas[0].name}` : "");
}

function setupPage() {
  const ready = readyMachines();
  const done = new Set(ready.map(([id]) => id));
  for (const id of done) picked.delete(id);
  for (const id of leaving) if (!done.has(id)) leaving.delete(id);
  const uses = (id) => NEEDS[id] || [MACHINES[id][3]];
  const asleep = (id) => done.has(id) && (!uses(id).every(running) || (id === "mister" && !data.shares.some((share) => share.id === "mister" && share.smb)));
  const go = el("button", {}, done.size ? "Save Changes" : "Set Everything Up");
  const needs = () => !data.share_password_set || (!service("samba") && [...picked].some((id) => MACHINES[id][3] === "samba"));
  const password = el("input", { type: "password", id: "setup-password", autocomplete: "new-password", minlength: 6 });
  const hint = el("p", { class: "soft" });
  /* What saving would uninstall, and what stays because another machine uses it */
  const plan = () => {
    const keep = [...done].filter((id) => !leaving.has(id)), needed = new Set([...picked, ...keep].flatMap(uses));
    const gone = [...new Set([...leaving].flatMap(uses))].filter((id) => service(id)), names = (ids) => ids.map((id) => service(id).title);
    return { keep, lost: names(gone.filter((id) => !needed.has(id))), kept: names(gone.filter((id) => needed.has(id))) };
  };
  const titles = (ids) => [...ids].map((id) => MACHINES[id][0]).join(", ");
  const news = el("div", { role: "status" });
  const undo = button("Undo", () => { picked.clear(); leaving.clear(); draw(); }, "quiet");
  const pending = el("div", { class: "pending" }, news, el("div", { class: "buttons" }, undo, go));
  const update = () => {
    const any = picked.size + leaving.size > 0, { lost, kept } = plan();
    go.disabled = undo.hidden = !any;
    pending.hidden = !any && done.size > 0;
    pending.classList.toggle("waiting", any);
    news.replaceChildren(...(!any ? [el("p", { class: "soft" }, "Tick at least one machine first.")] : [el("strong", {}, "Not saved yet"),
      picked.size ? el("p", {}, `Set up: ${titles(picked)}.`) : "",
      leaving.size ? el("p", {}, `Remove: ${titles(leaving)}. `, lost.length ? el("span", { class: "bad" }, `This uninstalls ${lost.join(" and ")}. `) : "", kept.length ? `${kept.join(" and ")} stays, because another machine uses it. ` : "", "Your games and saves stay.") : ""]));
    password.required = picked.size > 0 && needs();
    password.maxLength = picked.has("mac") || done.has("mac") ? 8 : 64;
    hint.textContent = `${needs() ? "" : "Leave empty to keep the one you have. "}Your machines sign in as '${data.user}' with this password. ${picked.has("mac") || done.has("mac") ? "Classic Macs only accept 6 to 8 characters here." : "Use at least 6 characters, and not your web app password."}`;
  };
  const choices = Object.entries(MACHINES).map(([id, [title, text, kind]]) => {
    const box = el("input", { type: "checkbox", id: `machine-${id}`, checked: picked.has(id) || (done.has(id) && !leaving.has(id)), onchange: () => { if (done.has(id)) leaving[box.checked ? "delete" : "add"](id); else picked[box.checked ? "add" : "delete"](id); mark(); update(); } });
    const note = el("span", {});
    const mark = () => {
      const out = leaving.has(id);
      note.className = out ? "bad" : done.has(id) && !asleep(id) ? "good" : "soft";
      note.textContent = out ? "Removed when you save" : asleep(id) ? "Installed, switched off" : done.has(id) ? "Already set up" : text;
    };
    mark();
    const tile = el("label", { class: `machine${done.has(id) ? " done" : ""}`, for: `machine-${id}` }, box, picture(kind, DRAWINGS[id]), el("strong", {}, title), note);
    if (!done.has(id)) return tile;
    const wake = async () => {
      if (id === "mister") await call("share_change", { name: "mister", smb: true, afp: false, read_only: false });
      return startJob("quick_setup", { devices: [id], password: "", keep: [...done].filter((other) => other !== id), remove: [] });
    };
    const how = MACHINES[id][4];
    const help = el("div", { class: "how" }, el("h3", {}, "How to Connect"), how ? how() : el("p", {}, service(MACHINES[id][3]).help), asleep(id) ? button("Switch On", wake, "quiet") : "");
    const own = data.machine_folders[id];
    const folder = data.own_folder.includes(id) && !asleep(id) ? el("div", { class: "own" }, icon("shares"), el("span", { title: own?.folders.join("\n") || "" }, own ? own.folders.map((path_) => path_.split("/").pop()).join(", ") : id === "dos" ? "The dos folder" : "Everything"),
      button("Change", () => chooseFolder(id, title), "quiet small")) : "";
    return el("div", { class: "machine-box" }, tile, help, folder);
  });
  update();
  return el("div", { class: "whole guide" },
    el("form", { class: "card", onsubmit: (event) => {
      event.preventDefault();
      attempt(go, async () => {
        const { keep, lost, kept } = plan();
        if (leaving.size && !confirm(`${lost.length ? `Uninstall ${lost.join(", ")}? Settings for ${lost.length > 1 ? "them" : "it"} are lost, but your games and saves stay.` : "Save these changes?"}${kept.length ? ` ${kept.join(", ")} stays, because other machines you ticked use it.` : ""}`)) return;
        await startJob("quick_setup", { devices: [...picked], password: password.value, keep, remove: [...leaving] });
        leaving.clear();
        password.value = "";
      });
    } }, el("h2", {}, el("b", {}, "1"), "What Do You Want to Connect?"), choices.some((node) => node.matches(".machine-box")) ? [el("div", { class: "machines set-up" }, choices.filter((node) => node.matches(".machine-box"))), el("h3", {}, "Add Another")] : "", el("div", { class: "machines" }, choices.filter((node) => !node.matches(".machine-box"))), done.size ? el("p", { class: "soft" }, "Tick a machine to add it, or untick it to remove it. Nothing happens until you press Save Changes. To just switch something off, go to ", el("a", { href: "#services" }, "Services"), ".") : "",
      el("h2", {}, el("b", {}, "2"), "Choose a Password for Your Machines"), el("label", { for: "setup-password" }, "Share password"), password, hint, pending),
    el("section", { class: "card" }, el("h2", {}, el("b", {}, "3"), "Add Your Games"),
      el("p", {}, "Already have them on a NAS? RetroLink can use them from there without copying anything."),
      link("Connect a NAS", "#storage/nas", "storage"),
      el("p", { class: "soft" }, "Or copy them into the 'roms' folder from a modern computer.")));
}

/* Daily copies of the saves and settings on a MiSTer */
function misterCard() {
  const name = field("mister-name", "Name", { value: data.misters.length ? "" : "mister", maxLength: 20, required: true });
  const host = field("mister-host", "MiSTer address", { placeholder: "192.168.1.30", required: true });
  const user = field("mister-user", "User name on the MiSTer", { value: "root", autocomplete: "off", required: true });
  const password = field("mister-password", "Password on the MiSTer", { type: "password", autocomplete: "off", placeholder: "1 unless you changed it" });
  const save = el("button", {}, "Back Up Now and Every Day");
  const form = el("form", { onsubmit: (event) => { event.preventDefault(); attempt(save, () => startJob("mister_add", { name: name.input.value.trim().toLowerCase(), host: host.input.value.trim(), user: user.input.value.trim(), password: password.input.value || "1" })); } },
    host.node, name.node, user.node, password.node, el("p", { class: "soft" }, "Your router's list of connected devices shows the MiSTer's address."), save);
  return card("discs", "MiSTer Backups", el("p", {}, "Copies saves, save states and settings from your MiSTer once a day while it is on. RetroLink only reads from it. Games, Wi-Fi passwords and scripts are not copied."),
    data.misters.length ? table(["MiSTer", "Address", "Last Checked", "Last Change", "Files", ""], data.misters.map((mister) => el("tr", {}, cells(el("strong", {}, mister.name), el("span", { class: "mono" }, mister.host), mister.last ? when(mister.last) : "Not yet", mister.changed ? when(mister.changed) : "Not yet", mister.files,
      el("div", { class: "buttons" }, button("Back Up Now", () => startJob("mister_backup", { name: mister.name }), "quiet small"), button("Open", () => { place.path = `backups/mister/${mister.name}`; location.hash = "#files"; }, "quiet small"), button("Remove", () => { if (confirm(`Stop backing up ${mister.name}? The backups you have are kept.`)) return startJob("mister_remove", { name: mister.name }); }, "danger small")))))) : "",
    el("details", { id: "mister-add" }, el("summary", {}, data.misters.length ? "Add Another MiSTer" : "Add a MiSTer"), form));
}

function devicesPage(chosen) {
  const online = live.devices.filter((device) => device.online);
  const moving = online.filter((device) => device.rate > ACTIVE).length;
  const device = live.devices.find((item) => idOf(item) === chosen);
  const seen = live.devices.filter((item) => item.seen);
  return el("div", { class: device || chosen === "add" ? "with-panel" : "whole" }, el("div", {},
    heading("devices", "Retro Devices", "Connected and known devices", link("Add Device", "#devices/add")),
    el("div", { class: "tiles" }, tile("clients", "Online", online.length), tile("services", "Known Devices", live.devices.length), tile("traffic", "Active Transfers", moving)),
    live.devices.length ? el("div", { class: "cards" }, live.devices.map((item) => deviceCard(item, item === device))) : el("section", { class: "card" }, el("p", {}, "No device has connected yet. Install a service, then connect to it from your device. It appears here by itself.")),
    seen.length ? card("logs", "Recently Connected", table(["Device", "IP Address", "Protocol", "Last Seen"], [...seen].sort((a, b) => b.seen - a.seen).slice(0, 8).map((item) => el("tr", {}, cells(
      el("span", { class: `dot ${item.online ? "good" : "off"} plain` }, el("a", { href: `#devices/${idOf(item)}` }, deviceName(item))), el("span", { class: "mono" }, item.ip || "None"), item.services.map((id) => data.services.find((service) => service.id === id)?.protocol || id).join(", "), el("span", { class: "mono" }, `${new Date(item.seen * 1000).toLocaleString()} (${when(item.seen)})`)))), "activity")) : "", misterCard()),
    chosen === "add" ? devicePanel(null) : device ? devicePanel(device) : "");
}

const idOf = (device) => device.key.replace(/[^a-z0-9]/gi, "");

function deviceCard(device, chosen) {
  const total = device.sent + device.received;
  const direction = device.sent >= device.received ? "read" : "write";
  return el("a", { class: `card device-card ${chosen ? "chosen" : ""} ${device.online ? "" : "asleep"}`, href: `#devices/${idOf(device)}` },
    el("span", { class: "photo" }, picture(looksLike(device), device.kind === "windows" ? "oldwindows" : undefined)),
    el("span", { class: "facts" }, el("strong", {}, deviceName(device)), pill(device.online ? "running" : "stopped", device.online ? "Online" : "Offline"),
      deviceIs(device) ? el("span", {}, deviceIs(device)) : "",
      el("span", { class: "pair" }, el("span", {}, "IP"), el("span", { class: "mono" }, device.ip || "none")),
      el("span", { class: "pair" }, el("span", {}, "Protocol"), el("span", {}, device.services.length ? protocols(device.services) : "none yet"))),
    el("span", { class: "foot" }, icon(device.online ? "swap" : "clock"), device.seen ? `Last seen: ${when(device.seen)}` : "Never connected",
      el("span", {}, !device.online ? "Not connected" : device.rate > ACTIVE ? `${speed(device.rate)} (${direction})` : total ? `Moved ${size(total)}` : "No active transfer")));
}

/* Protocols without connections, so there is nothing to see */
const UNSEEN = { mac: "Over AppleTalk, a Mac works but shows as offline.", playstation: "With UDPFS, a PlayStation 2 works but shows as offline." };
function devicePanel(device) {
  const address = field("device-address", "IP or hardware address", { placeholder: "192.168.1.30" });
  const name = field("device-name", "Name", { value: device?.name || "", required: !device, maxLength: 40, placeholder: "Living room Mac" });
  const kind = field("device-kind", "What is it?", {}, Object.entries(KINDS));
  kind.input.value = device?.kind || "mac";
  const photo = el("div", { class: "photo" }, picture(kind.input.value));
  kind.input.addEventListener("change", () => photo.replaceChildren(picture(kind.input.value)));
  const save = el("button", {}, device ? "Save" : "Add Device");
  const back = async () => { await refresh(); location.hash = "#devices"; };
  const fact = (title, value) => el("div", {}, el("dt", {}, title), el("dd", { class: "mono" }, value));
  return el("aside", { class: "card panel", id: "panel", "aria-label": device ? deviceName(device) : "Add Device" },
    el("h2", {}, icon("devices"), device ? deviceName(device) : "Add Device"), photo,
    device ? el("dl", {}, device.system ? fact("System", device.system) : "", device.host ? fact("Computer Name", device.host) : "", fact("IP Address", device.ip || "None"), device.key !== device.ip ? fact("Hardware Address", device.key) : "", fact("Sent to It Now", device.online ? size(device.sent) : "–"), fact("Received from It", device.online ? size(device.received) : "–")) : el("p", { class: "soft" }, "Devices add themselves when they connect. Use this to name one beforehand."),
    device && !device.online && UNSEEN[device.kind] ? el("p", { class: "note" }, icon("info"), UNSEEN[device.kind]) : "",
    el("form", { onsubmit: (event) => {
      event.preventDefault();
      attempt(save, async () => {
        const values = { name: name.input.value, kind: kind.input.value };
        await (device ? call("device_save", { key: device.key, ...values }) : call("device_add", { address: address.input.value, ...values }));
        await back();
      });
    } }, device ? "" : address.node, name.node, kind.node, save),
    el("div", { class: "buttons end" }, device ? button("Forget Device", async () => { await call("device_forget", { key: device.key }); await back(); }, "danger") : "", el("a", { href: "#devices" }, "Close")));
}

/* -- shares ----------------------------------------------------------------- */

const service = (id) => data.services.find((item) => item.id === id && item.installed);
const running = (id) => service(id) && statusOf(service(id)) === "running";

/* Every folder that devices can open, with how to reach it */
function allShares() {
  const used = store?.usage?.folders;
  const sum = (names) => used ? names.reduce((total, name) => total + (used[name] || 0), 0) : null;
  const ftp = (folder) => running("ftp") ? `ftp://${data.ip}/${folder}` : null;
  const shares = data.shares.map((share) => {
    const layout = data.layouts.find((item) => share.layout && item.id === share.id);
    const all = share.id === "retrolink";
    return { id: `s-${share.id}`, key: share.id, name: share.title, folder: share.folder, layout, all, own: !all && !layout, on: share, readOnly: share.read_only,
      text: all ? "All games, saves and settings folders." : layout ? `${layout.summary}.` : data.machine_folders[share.id] ? `Shows ${data.machine_folders[share.id].folders.join(" and ")}. Chosen in the Setup Guide.` : "A share you made.",
      smb: share.smb && running("samba") ? `\\\\${data.hostname}\\${share.id}` : null, afp: share.afp && running("netatalk") ? `afp://${data.ip}/${all ? "RetroLink" : share.id}` : null,
      ftp: ftp(share.folder), used: all && used ? sum(Object.keys(used)) : null };
  });
  const dos = service("etherdfs");
  if (dos) shares.splice(1, 0, { id: "dos", name: "DOS Drive", folder: "dos", text: "The drive DOS PCs get with EtherDFS. It has no password.", dos: running("etherdfs"), isDos: true, ftp: ftp("dos"),
    smb: shares[0].smb && `${shares[0].smb}\\dos`, readOnly: dos.settings.find((setting) => setting.key === "read_only").value, used: sum(["dos"]) });
  return shares;
}

function sharesPage(chosen) {
  const shares = allShares();
  const share = shares.find((item) => item.id === chosen || item.key === chosen);
  const used = shares[0].used;
  const kinds = [["SMB", "samba"], ["AFP", "netatalk"], ["FTP", "ftp"], ["DOS", "etherdfs"]].filter(([, id]) => running(id));
  const chips = (item) => kinds.filter(([name]) => name === "DOS" ? item.dos : item[name.toLowerCase()]).map(([name]) => chip(name));
  /* SMB and AFP switch per share, right in the list */
  const switches = (item) => [["smb", "samba", "SMB"], ["afp", "netatalk", "AFP"]].filter(([key, id]) => item.on && running(id) && !(key === "afp" && item.layout)).map(([key, , name]) => {
    const on = item.on[key];
    const node = el("button", { type: "button", class: `chip ${on ? "" : "off"}`, title: `${name} is ${on ? "on" : "off"} for ${item.name}. Click to turn it ${on ? "off" : "on"}`, onclick: () => attempt(node, () => startJob("share_change", { name: item.key, smb: item.on.smb, afp: item.on.afp, read_only: item.on.read_only, [key]: !on })) }, name);
    node.setAttribute("aria-pressed", String(on));
    return node;
  });
  const access = (item) => {
    const text = item.readOnly ? "Read-only" : "Read/write";
    const node = el("button", { type: "button", class: "plain", title: `Click to make it ${item.readOnly ? "read/write" : "read-only"}`, onclick: () => attempt(node, () => item.isDos ? startJob("install", { service: "etherdfs", settings: { read_only: !item.readOnly } }) : startJob("share_change", { name: item.key, smb: item.on.smb, afp: item.on.afp, read_only: !item.readOnly })) }, text);
    return node;
  };
  const off = data.layouts.filter((layout) => !layout.enabled);
  const panel = chosen === "new" ? newShare() : share ? sharePanel(share) : "";
  return el("div", { class: panel ? "with-panel" : "whole" }, el("div", {},
    heading("shares", "Network Shares", "Shared folders and who can open them", link("Create Share", "#shares/new")),
    el("div", { class: "tiles" }, tile("shares", "Shares", shares.length), tile("storage", "Storage in Use", used === null ? "Measuring…" : size(used)), tile("traffic", "Protocols", kinds.length, " ", el("span", { class: "chips beside" }, kinds.map(([name]) => chip(name))))),
    kinds.length ? "" : el("p", { class: "warn" }, icon("warning"), el("span", {}, "Nothing can open these yet. ", el("a", { href: "#services" }, "Install a service"), " first.")),
    el("section", { class: "card flush" }, el("h2", {}, icon("logs"), "Shared Folders"), table(["Share", "Folder Path", "Protocols", "Used By", "Access", "Usage", ""], shares.map((item) => el("tr", { class: item === share ? "chosen" : "", onclick: (event) => { if (!event.target.closest("a, button")) location.hash = `#shares/${item.id}`; } }, cells(
      el("span", { class: "device" }, icon("shares"), el("a", { href: `#shares/${item.id}` }, item.name)), path(`${data.storage}${item.folder && "/"}${item.folder}`), el("span", { class: "chips" }, switches(item), chips(item).filter((node) => !item.on || !["SMB", "AFP"].includes(node.textContent))), usersOf(item).length ? el("a", { class: "users", href: "#setup", title: "Change this in the Setup Guide" }, usersOf(item).join(", ")) : el("span", { class: "soft" }, "–"), access(item), item.used === null ? item.layout ? el("span", { class: "soft", title: "A layout shows the same games under other names" }, "No extra space") : "–" : size(item.used), item.isDos ? "" : removeShare(item, "small")))), "services shares")),
    off.length ? card("services", "Ready-made Layouts", el("p", { class: "soft" }, "Show your games under the folder names a device expects, without using more space."), el("div", { class: "layouts" }, off.map((layout) => el("div", { class: "row" }, el("div", {}, el("strong", {}, layout.name), el("small", {}, layout.summary)), toggle(false, `${layout.name} layout`, () => startJob("layout", { layout: layout.id, enabled: true })))))) : "",
    shortcutsCard(), filesCard()), panel);
}

function copyable(text) {
  const copy = button("", async () => {
    if (navigator.clipboard) await navigator.clipboard.writeText(text);
    else { getSelection().selectAllChildren(box); document.execCommand("copy"); }
    copy.replaceChildren(icon("check"));
    setTimeout(() => copy.replaceChildren(icon("copy")), 1500);
  }, "quiet");
  copy.append(icon("copy"));
  copy.setAttribute("aria-label", `Copy ${text}`);
  const box = el("div", { class: "mono text" }, text);
  return el("div", { class: "copy" }, box, copy);
}

/* A share of your own is deleted, a layout is turned off, and "Everything" stops being offered */
function removeShare(share, style = "") {
  if (share.layout?.used_by.length || share.all && !share.on.smb && !share.on.afp) return "";
  const label = share.own ? "Delete share" : share.layout ? "Turn off layout" : "Stop sharing";
  const act = async () => {
    if (!confirm(share.all ? "Stop sharing everything over SMB and AFP? Other shares keep working, and you can turn it on again here." : `${label} ${share.name}? Its files are kept.`)) return;
    await (share.own ? startJob("share_remove", { name: share.key }) : share.layout ? startJob("layout", { layout: share.key, enabled: false }) : startJob("share_change", { name: share.key, smb: false, afp: false, read_only: share.readOnly }));
    if (!share.all) location.hash = "#shares";
  };
  const node = button(style ? "" : label, act, `danger ${style}`);
  if (style) { node.append(icon("trash")); node.setAttribute("aria-label", `${label} ${share.name}`); node.title = label; }
  return node;
}

/* Files: look around and upload from the browser */
const place = { path: "", list: null, sending: null };
const PART = 2 * 1024 * 1024;

function encode(buffer) {
  return new Promise((done, failed) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result.slice(reader.result.indexOf(",") + 1));
    reader.onerror = () => failed(new Error("That file could not be read"));
    reader.readAsDataURL(buffer);
  });
}

async function sendFiles(files, show, folder = place.path) {
  if (place.sending) throw new Error("Wait for the other upload first");
  place.sending = { stop: false };
  const problems = [];
  try {
    for (const [index, file] of files.entries()) {
      const path_ = folder ? `${folder}/${file.name}` : file.name;
      try {
        let offset = 0;
        do {
          if (place.sending.stop) { await call("upload_stop", { path: path_ }); return ["Stopped"]; }
          const part = file.slice(offset, offset + PART);
          await call("upload", { path: path_, offset, size: file.size, data: part.size ? await encode(part) : "" });
          offset += part.size;
          show(`${file.name} (${index + 1} of ${files.length})`, file.size ? offset / file.size : 1);
        } while (offset < file.size);
      } catch (error) {
        if (!signedIn) return problems;
        problems.push(`${file.name}: ${error.message}`);
      }
    }
  } finally { place.sending = null; }
  return problems;
}

/* Recognises cartridge games by their contents */
async function gamesCard(box, openImport) {
  const run = (action, folder = "") => startJob("rom_check", { action, folder });
  const names = (list, line) => el("ul", { class: "names mono" }, list.map((item) => el("li", {}, line(item))));
  let report = {};
  try { report = await call("rom_report"); } catch { /* shown without results */ }
  const systems = Object.entries(report.systems || {}).sort();
  const last = report.import;
  box.replaceChildren(...[el("h2", {}, icon("health"), "Sort & Check Games"),
    el("p", {}, "Upload cartridge games to the import folder, and RetroLink recognises each one, names it properly and moves it to the right system. It can also check the games you have against lists of known good copies. Nothing is deleted or replaced."),
    el("p", { class: "soft" }, "Covers Nintendo, Sega and Atari cartridges, PC Engine, Neo Geo Pocket, WonderSwan, ColecoVision, Vectrex, ZX Spectrum and more. Disc games are not covered, nor are Atari ST, Mac and DOS programs."),
    el("div", { class: "buttons" }, button("Open the Import Folder", openImport), button("Sort the Import Folder", () => run("import"), "quiet"), button("Check My Games", () => run("check"), "quiet")),
    last ? el("details", {}, el("summary", {}, `Last sorted ${when(last.time)}: ${plural(last.moved_count, "game")} moved, ${last.unknown.length} not recognised, ${last.already.length} already there`), names(last.moved, ([from, to]) => `${from} → ${to}`), last.unknown.length ? [el("h3", {}, "Not Recognised"), names(last.unknown, String)] : "", last.already.length ? [el("h3", {}, "Already There"), names(last.already, String)] : "", last.failed.length ? [el("h3", {}, "Couldn't Be Moved"), names(last.failed, String)] : "") : "",
    systems.length ? [el("h3", {}, `Checked ${when(report.time)}`), table(["System", "Good", "Other Name", "Not Recognised", ""], systems.map(([name, found]) => el("tr", {}, cells(
      el("span", { class: "mono" }, name), el("span", { class: "good" }, found.good + found.renamed), found.misnamed_count, found.unknown_count,
      el("div", {}, found.misnamed_count ? button("Fix Names", () => { if (confirm(`Rename ${plural(found.misnamed_count, "game")} in ${name} to the names in the list?`)) return run("rename", name); }, "quiet small") : "",
        found.misnamed.length + found.unknown.length ? el("details", {}, el("summary", {}, "Show"), names(found.misnamed, ([from, to]) => `${from} → ${to}`), names(found.unknown, (item) => `${item}: not recognised`)) : ""))))), el("p", { class: "soft" }, "Not recognised doesn't mean broken: hacks, translations and homebrew are often not in the lists.")] : report.time ? el("p", { class: "soft" }, "No cartridge games were found in the roms folders.") : ""].flat());
}

/* All folders as a tree. Each one is only read when it is opened */
function folderTree(open) {
  const nodes = new Map(), box = el("nav", { class: "tree" });
  box.setAttribute("aria-label", "Folders");
  const add = (path_, title) => {
    const list = el("ul", { hidden: true }), arrow = el("button", { type: "button", class: "arrow", title: `Show what is in ${title}` }, "▸");
    const name = el("button", { type: "button", class: "plain", onclick: () => open(path_) }, icon(path_ ? "shares" : "storage"), el("span", {}, title));
    const node = { name, list, read: false, async show(again) {
      if (!node.read || again) {
        node.read = true;
        try {
          const names = await call("browse", { path: path_ });
          list.replaceChildren(...names.map((child) => { const full = path_ ? `${path_}/${child}` : child; return (nodes.get(full) || add(full, child)).item; }));
          arrow.classList.toggle("none", !names.length);
        } catch { node.read = false; }
      }
      list.hidden = false;
      arrow.textContent = "▾";
      arrow.setAttribute("aria-expanded", "true");
    } };
    arrow.setAttribute("aria-expanded", "false");
    arrow.setAttribute("aria-label", `Folders in ${title}`);
    arrow.onclick = () => { if (list.hidden) return node.show(); list.hidden = true; arrow.textContent = "▸"; arrow.setAttribute("aria-expanded", "false"); };
    node.item = el("li", {}, el("div", {}, arrow, name), list);
    nodes.set(path_, node);
    return node;
  };
  box.append(el("ul", {}, add("", "All Files").item));
  /* Opens the tree down to a folder and marks it */
  const mark = async (path_, again = false) => {
    const parts = path_ ? path_.split("/") : [];
    for (let at = 0; at <= parts.length; at++) await nodes.get(parts.slice(0, at).join("/"))?.show(again && at === parts.length);
    for (const [key, node] of nodes) node.name.toggleAttribute("aria-current", key === path_);
    nodes.get(path_)?.name.scrollIntoView({ block: "nearest" });
  };
  return { box, mark };
}

function filesPage() {
  const tree = folderTree((path_) => open(path_));
  const area = el("section", { class: "card drop" });
  const status = el("div", {});
  const open = async (path_, fresh = false) => {
    area.replaceChildren(loading());
    let list = { folders: [], files: [] }, problem = "";
    try { list = await call("folder", { path: path_ }); } catch (error) { problem = error.message; }
    if (!area.isConnected && document.contains(status)) return;
    place.path = path_;
    tree.mark(path_, fresh);
    const inside = (name) => path_ ? `${path_}/${name}` : name;
    const parts = path_ ? path_.split("/") : [];
    const crumbs = [el("button", { type: "button", class: "plain", onclick: () => open("") }, "All Files"), ...parts.flatMap((part, at) => [" / ", el("button", { type: "button", class: "plain", onclick: () => open(parts.slice(0, at + 1).join("/")) }, part)])];
    const input = el("input", { type: "file", id: "upload", multiple: true, hidden: true, onchange: () => send([...input.files]) });
    const make = button("New Folder", async () => {
      const name = prompt("Name of the new folder");
      if (name?.trim()) { await call("folder_make", { path: inside(name.trim()) }); await open(path_, true); }
    }, "quiet");
    const work = (method, name) => startJob(method, { path: inside(name) });
    const mount = (name) => { more.image = inside(name); location.hash = "#discs"; };
    area.replaceChildren(el("div", { class: "crumbs" }, crumbs), problem ? el("p", { class: "bad" }, problem) : "",
      el("div", { class: "buttons" }, button([icon("plus"), "Upload Files Here"], () => input.click()), make, input),
      el("p", { class: "soft" }, "Files you upload or drop here go to ", el("strong", {}, path_ ? place.path : "the top folder"), "."),
      list.folders.length + list.files.length ? el("ul", { class: "listing" },
        list.folders.map((name) => el("li", {}, button([icon("shares"), name], () => open(inside(name)), "plain"))),
        list.files.map(([name, bytes, image]) => el("li", {}, el("span", { class: "file" }, icon(image ? "discs" : "logs"), name), el("span", { class: "soft mono" }, size(bytes)), /\.(zip|7z|rar|lha|lzh|arj|cab|zoo|tar|tgz|tar\.gz)$/i.test(name) ? button("Unpack", () => work("unpack", name), "quiet small") : "",
          /\.(cue|gdi|iso)$/i.test(name) ? button("Make CHD", () => work("squeeze", name), "quiet small") : "", image ? button("Mount", () => mount(name), "quiet small") : ""))) : problem ? "" : el("p", { class: "soft empty" }, "This folder is empty. Drop files here to upload them."));
  };
  const send = async (files) => {
    if (!files.length) return;
    const text = el("p", {}, "Starting…"), track = el("div", {});
    status.replaceChildren(el("section", { class: "card" }, text, track, button("Stop", () => { if (place.sending) place.sending.stop = true; }, "quiet small")));
    let problems;
    try { problems = await sendFiles(files, (name, part) => { text.textContent = `Uploading ${name}: ${Math.round(part * 100)}%`; track.replaceChildren(bar(part, "teal")); }); } catch (error) { problems = [error.message]; }
    status.replaceChildren(el("section", { class: "card" }, problems.length ? problems.map((line) => el("p", { class: "bad" }, line)) : el("p", { class: "good" }, `Uploaded ${plural(files.length, "file")}.`)));
    await open(place.path);
  };
  for (const kind of ["dragenter", "dragover"]) area.addEventListener(kind, (event) => { event.preventDefault(); area.classList.add("over"); });
  for (const kind of ["dragleave", "drop"]) area.addEventListener(kind, (event) => { event.preventDefault(); area.classList.remove("over"); });
  area.addEventListener("drop", (event) => send([...event.dataTransfer.files]));
  open(place.path);
  const sorter = el("section", { class: "card" });
  gamesCard(sorter, async () => { await call("folder_make", { path: "import" }).catch(() => {}); await open("import", true); area.scrollIntoView(); });
  return el("div", { class: "whole" }, heading("files", "Files", "Choose a folder, then drop your games on it"), status, el("div", { class: "browser" }, el("section", { class: "card" }, tree.box), area), sorter);
}

/* Discs: images opened on the server */
function discsPage() {
  const name = field("disc-name", "Name for the disc (up to 8 letters and digits)", { maxLength: 8, pattern: "[A-Za-z0-9][A-Za-z0-9_\\-]*", placeholder: "GAME" });
  const chosen = el("strong", {}, "None yet");
  const submit = el("button", { disabled: true }, icon("discs"), "Mount Disc");
  let image = "";
  const choose = (path_, short) => { image = path_; chosen.textContent = path_ || "None yet"; name.input.value = short || ""; submit.disabled = !path_; };
  const pick = (file) => choose(file, file.split("/").pop().replace(/\.[^.]*$/, "").toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 8) || "DISC");
  if (more.image) {       // chosen on the Files page
    pick(more.image);
    delete more.image;
  }
  /* Uploads go to the 'discs' folder, and are then ready to mount */
  const status = el("div", {});
  const input = el("input", { type: "file", id: "disc-upload", accept: ".iso,.img,.ima,.vfd,.flp,.st", hidden: true, onchange: () => send([...input.files]) });
  const send = async (files) => {
    if (!files.length) return;
    const file = files[0];
    const say = (text, bad) => status.replaceChildren(el("p", { class: bad ? "bad" : "good" }, text));
    if (files.length > 1) return say("Upload one image at a time", true);
    if (!/\.(iso|img|ima|vfd|flp|st)$/i.test(file.name)) return say("Choose a disc image: .iso, .img, .ima, .vfd, .flp or .st", true);
    const text = el("p", {}, "Starting…"), track = el("div", {});
    status.replaceChildren(text, track, button("Stop", () => { if (place.sending) place.sending.stop = true; }, "quiet small"));
    try {
      if (!(await call("browse", { path: "" })).includes("discs")) await call("folder_make", { path: "discs" });
      const problems = await sendFiles([file], (_, part) => { text.textContent = `Uploading ${file.name}: ${Math.round(part * 100)}%`; track.replaceChildren(bar(part, "teal")); }, "discs");
      if (problems.length) return say(problems[0], true);
      pick(`discs/${file.name}`);
      say(`${file.name} is uploaded. Check the name below, then choose Mount disc.`);
    } catch (error) { say(error.message, true); } finally { input.value = ""; }
  };
  const drop = (form) => {
    for (const kind of ["dragenter", "dragover"]) form.addEventListener(kind, (event) => { event.preventDefault(); form.classList.add("over"); });
    for (const kind of ["dragleave", "drop"]) form.addEventListener(kind, (event) => { event.preventDefault(); form.classList.remove("over"); });
    form.addEventListener("drop", (event) => send([...event.dataTransfer.files]));
    return form;
  };
  let first = Boolean(image);
  return el("div", { class: "whole guide" }, heading("discs", "Discs & Floppies", "Open disc images here, and use them on your old computers"),
    card("discs", "Mounted Discs", data.discs.length ? data.discs.map((disc) => {
      const eject = button("Eject", () => startJob("disc_eject", { name: disc.name }), "quiet");
      return el("div", { class: "disc" }, icon("discs"), el("div", {}, el("h3", {}, disc.name), el("small", { class: "block soft" }, disc.source),
        el("div", { class: "disc-line" }, service("samba") ? copyable(`\\\\${data.hostname}\\${disc.name}`) : "", eject), service("etherdfs") ? el("p", {}, "On a DOS PC: ", el("span", { class: "mono" }, `F:\\${disc.name}`)) : ""));
    }) : el("p", { class: "soft" }, "No disc is mounted. Choose an image below.")),
    drop(el("form", { class: "card drop", onsubmit: (event) => { event.preventDefault(); attempt(submit, () => startJob("disc_mount", { path: image, name: name.input.value.trim() })); } },
      el("h2", {}, icon("plus"), "Mount a Disc"), el("p", { class: "soft" }, "Upload an image or drop it here, or click through to one on this server or your NAS. CDs and DVDs (.iso) and DOS or Atari ST floppies (.img, .ima, .st) work. The file is never changed."),
      button([icon("plus"), "Upload an Image"], () => input.click()), input, status,
      folderPicker("", () => { if (!first) choose(""); first = false; }, choose), el("p", {}, "Disc: ", chosen), name.node, submit)),
    card("info", "Using a Disc", el("h3", {}, "Windows 95, 98 and Later"), el("p", {}, "Right-click Network Neighborhood, choose Map Network Drive, pick a letter such as D: and type the address above. Old Windows needs SMB1, which the setup guide turns on."),
      el("h3", {}, "DOS"), el("p", {}, "The disc is a folder on the DOS drive."),
      el("h3", {}, "When a Game Insists on a Real CD"), el("p", {}, "A mounted disc is a shared folder, so copy protection and CD music don't work with it. Use a virtual CD drive on the old computer instead, and give it the ISO file from a share: Daemon Tools on Windows 98, or SHSUCDHD with SHSUCDX on DOS.")));
}

/* Click through folders to choose one. Works for a NAS too. With pickImage it offers ISO files as well */
function folderPicker(start, choose, pickImage = null) {
  const box = el("div", { class: "picker" });
  const open = async (where_) => {
    box.replaceChildren(loading());
    let names = [], images = [], problem = "";
    try {
      if (pickImage) ({ folders: names, images } = await call("browse_discs", { path: where_ }));
      else names = await call("browse", { path: where_ });
    } catch (error) { problem = error.message; }
    const parts = where_ ? where_.split("/") : [];
    choose(where_);
    box.replaceChildren(
      el("p", { class: "mono" }, parts.length ? button("‹ Back", () => open(parts.slice(0, -1).join("/")), "quiet small") : "", ` ${where_ || "Choose a folder"}`),
      problem ? el("p", { class: "bad" }, problem) : "",
      el("ul", {}, names.map((name) => el("li", {}, button([icon("shares"), name], () => open(where_ ? `${where_}/${name}` : name), "plain"))),
        images.map(([name, short]) => el("li", {}, button([icon("discs"), name], () => pickImage(where_ ? `${where_}/${name}` : name, short), "plain")))),
      names.length || images.length || problem ? "" : el("p", { class: "soft" }, pickImage ? "No folders or disc images in here." : "No folders in here."));
  };
  open(start);
  return box;
}

function shortcutsCard() {
  const list = more.shortcuts || [];
  let target = "";
  const chosen = el("strong", {}, "None yet");
  const folder = field("shortcut-folder", "Show it in", { value: "dos", maxLength: 64, placeholder: "dos" });
  const name = field("shortcut-name", "Name", { maxLength: 64, required: false });
  const submit = el("button", { disabled: true }, "Add Shortcut");
  const details = el("details", { id: "shortcut-new", ontoggle: () => {
    if (!details.open || details.dataset.ready) return;
    details.dataset.ready = "1";
    place.replaceChildren(folderPicker(data.nas.length ? "nas" : "", (path_) => {
      target = path_;
      chosen.textContent = path_ || "None yet";
      name.input.value = path_.split("/").pop();
      submit.disabled = !path_ || path_ === "nas";
    }));
  } });
  const place = el("div", {});
  details.append(el("summary", {}, "Add a Shortcut"), el("form", { onsubmit: (event) => { event.preventDefault(); attempt(submit, () => startJob("shortcut_add", { target, folder: folder.input.value.trim(), name: name.input.value.trim() })); } },
    place, el("p", {}, "Folder: ", chosen), folder.node, name.node, submit));
  return card("network", "Folder Shortcuts", el("p", { class: "soft" }, "Show a folder from your NAS inside another one, such as DOS games inside the DOS drive. Nothing is copied."),
    list.length ? el("div", {}, list.map((item) => {
      const remove = el("button", { type: "button", class: "danger small", title: `Remove ${item.path}`, onclick: () => attempt(remove, () => startJob("shortcut_remove", { path: item.path })) }, icon("trash"));
      remove.setAttribute("aria-label", remove.title);
      return el("div", { class: "row proto" }, el("div", {}, el("strong", {}, item.path), el("small", { class: "block" }, item.missing ? "Waiting for its NAS to be connected: " : "Shows ", item.target)), remove);
    })) : "", details);
}

function sharePanel(share) {
  const addresses = [share.smb, share.afp, share.ftp].filter(Boolean);
  const change = (values) => startJob("share_change", { name: share.key, smb: share.on.smb, afp: share.on.afp, read_only: share.on.read_only, ...values });
  const access = field("share-access", "Access", {}, [["rw", "Read/write"], ["ro", "Read-only"]]);
  access.input.value = share.readOnly ? "ro" : "rw";
  access.input.addEventListener("change", () => attempt(access.input, () => {
    const only = access.input.value === "ro";
    return share.isDos ? startJob("install", { service: "etherdfs", settings: { read_only: only } }) : change({ read_only: only });
  }));
  const row = (id, title, on, action, note = "") => el("div", { class: "row proto" }, el("div", {}, el("strong", {}, title), note ? el("small", { class: "block" }, note) : ""), service(id) ? toggle(on, `${title} for ${share.name}`, action) : el("a", { href: `#services/${id}` }, "Install"));
  const stopped = (id) => service(id) && !running(id) ? "The service is stopped" : "";
  const whole = (id) => () => startJob("control", { service: id, action: running(id) ? "stop" : "start" });
  return el("aside", { class: "card panel", id: "panel", "aria-label": share.name },
    el("div", { class: "panel-head" }, icon("shares"), el("div", {}, el("h2", {}, share.name), path(`${data.storage}${share.folder && "/"}${share.folder}`))),
    el("p", {}, share.text), usersOf(share).length ? el("p", {}, el("strong", {}, "Used by: "), `${usersOf(share).join(", ")}. `, el("a", { href: "#setup" }, "Change")) : "", share.layout?.note ? el("p", { class: "warn" }, icon("warning"), share.layout.note) : "",
    el("h3", {}, "Protocols"),
    share.isDos ? row("etherdfs", "EtherDFS", share.dos, whole("etherdfs"), "For DOS PCs") : [
      row("samba", "SMB", share.on.smb, () => change({ smb: !share.on.smb }), stopped("samba") || "Windows, MiSTer, modern Macs"),
      share.layout ? "" : row("netatalk", "AFP", share.on.afp, () => change({ afp: !share.on.afp }), stopped("netatalk") || "Classic Macs")],
    row("ftp", "FTP", running("ftp"), whole("ftp"), "One switch for all shares, as FTP opens every folder"),
    access.node, el("p", { class: "soft" }, share.isDos ? "Applies to DOS PCs." : share.all ? "Applies to SMB and AFP." : `Applies to SMB${share.layout ? "" : " and AFP"} here. These files can still be changed through 'Everything' or FTP if those allow it.`),
    el("h3", {}, "Client Connection"), addresses.length ? [addresses.map(copyable), el("p", { class: "soft" }, `Sign in as '${data.user}' with the share password.`)] : el("p", { class: "soft" }, share.dos ? "DOS PCs find it by themselves." : "Turn on a protocol to connect."),
    share.dos ? el("p", {}, el("a", { href: "#services/etherdfs" }, "Make a setup disk for a DOS PC")) : "",
    share.layout?.used_by.length ? el("p", { class: "soft" }, `This layout is needed by ${share.layout.used_by.join(", ")}.`) : "",
    el("div", { class: "buttons end" }, share.isDos ? "" : removeShare(share), el("a", { href: "#shares" }, "Close")));
}

function newShare() {
  const name = field("share-name", "Name", { maxLength: 24, placeholder: "Transfers" });
  const folders = el("datalist", { id: "share-folders" });
  const folder = field("share-folder", "Folder (empty for a new one)", { required: false, placeholder: "roms/atari" });
  folder.input.setAttribute("list", "share-folders");
  call("share_folders").then((list) => folders.append(...list.map((value) => el("option", { value })))).catch(() => {});
  const check = (id, text, on) => { const input = el("input", { type: "checkbox", id, checked: on }); return { input, node: el("label", { class: "check", for: id }, input, text) }; };
  const smb = check("share-smb", "SMB: Windows, MiSTer, modern Macs", true);
  const afp = check("share-afp", "AFP: classic Macs", Boolean(service("netatalk")));
  const access = field("share-access", "Access", {}, [["rw", "Read/write"], ["ro", "Read-only"]]);
  const submit = el("button", {}, "Create Share");
  return el("aside", { class: "card panel", id: "panel", "aria-label": "Create Share" }, el("h2", {}, icon("plus"), "Create Share"), el("p", { class: "soft" }, `Share any folder inside ${data.storage}, or a connected NAS. Leave the folder empty to make a new one, or enter / for everything.`),
    el("form", { onsubmit: (event) => { event.preventDefault(); attempt(submit, () => startJob("share_add", { name: name.input.value.trim(), folder: folder.input.value.trim().replace(/(?!^)\/+$|^\/+(?=.)/g, ""), smb: smb.input.checked, afp: afp.input.checked, read_only: access.input.value === "ro" })); } }, name.node, el("div", {}, folder.node, folders), smb.node, afp.node, access.node, submit), el("p", {}, el("a", { href: "#shares" }, "Close")));
}

let fileFilter = "";
function filesCard() {
  const body = el("div", {});
  const tabs = el("div", { class: "tabs" });
  const fill = () => {
    tabs.replaceChildren(...[["", "All"], ["written", "Written"], ["read", "Read"]].map(([id, text]) => {
      const tab = el("button", { type: "button", onclick: () => { fileFilter = id; fill(); } }, text);
      tab.setAttribute("aria-pressed", String(fileFilter === id));
      return tab;
    }));
    const shown = (files || []).filter((item) => !fileFilter || item.action === fileFilter).slice(0, 12);
    const client = (address) => { const found = live.devices.find((device) => device.ip === address || device.key === address); return found ? deviceName(found) : address; };
    body.replaceChildren(shown.length ? table(["Time", "Activity", "File", "Share", "Client"], shown.map((item) => el("tr", {}, cells(el("span", { class: "mono" }, new Date(item.time * 1000).toLocaleString()), el("span", { class: `act ${item.action}` }, icon(item.action === "written" ? "up" : "down"), capital(item.action)), el("span", { title: item.file }, item.file.split("/").pop()), item.share, client(item.client)))), "files") : el("p", { class: "soft" }, files === null ? loading() : "No files used lately."));
  };
  fill();
  return el("section", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, icon("clock"), "Recent File Activity"), tabs), body, el("p", { class: "soft" }, "Covers SMB, FTP and DOS PCs."));
}

/* -- storage ---------------------------------------------------------------- */

const PARTS = [["Games", "teal", ["roms"]], ["Saves", "violet", ["saves", "savestates"]], ["BIOS files", "blue", ["bios"]], ["DOS Drive", "yellow", ["dos"]], ["Your shares", "pink", ["shares"]]];
const MAKERS = { nec: "NEC", snk: "SNK", msx: "MSX", ibm: "IBM" };

/* What the storage is connected to, and how */
function connectionsCard() {
  const list = store?.connections;
  const fact = (name, ...value) => el("div", {}, el("dt", {}, name), el("dd", {}, ...value));
  return card("network", "Connected Storage", !list ? loading() : !list.length ? el("p", { class: "soft" }, "Nothing yet. Connect a NAS or add a drive to use more space.") : el("div", { class: "links" }, list.map((item) => el("div", { class: "item" },
    el("div", { class: "store" }, pixels(item.kind === "nas" ? "nas" : "ssd"),
      el("div", {}, el("div", { class: "store-head" }, el("h3", {}, item.kind === "nas" ? nasName(item.name) : capital(item.name)), item.connected ? pill("running", "Connected") : pill("stopped", item.kind === "nas" ? "Connects when used" : "Unplugged")), el("p", { class: "soft mono" }, item.from),
        item.space ? [bar((item.space.total - item.space.free) / item.space.total, item.space.free / item.space.total < 0.1 ? "amber" : "teal"), el("p", { class: "soft" }, `${size(item.space.total - item.space.free)} used of ${size(item.space.total)}, ${size(item.space.free)} free`)] : "")),
    el("dl", { class: "store-facts" }, fact("Connection", item.kind === "nas" ? `${item.how} over the network` : `Drive in this server, ${item.how}`), item.kind === "nas" ? [fact("Signed In As", item.user), item.connected ? fact("Encrypted", item.encrypted ? "Yes" : "No") : ""] : "",
      fact("Devices Can", item.writable ? el("span", { class: "amber" }, "Read and change files") : "Only read files"), fact("Mount Point", el("span", { class: "mono" }, item.path))),
    el("div", { class: "store-shown" }, el("span", { class: "soft" }, "Shown In"), el("span", {}, item.folders.length ? item.folders.map(chip) : "Its own folder only")),
    item.kind === "drive" ? el("div", { class: "buttons" }, el("a", { class: "button quiet", href: "#shares" }, "Share It"), button("Disconnect", () => { if (confirm(`Disconnect ${item.name}? Its files stay on the drive.`)) return startJob("drive_remove", { name: item.name }); }, "danger")) : ""))));
}

function driveAdder() {
  const free = store?.free;
  const row = (drive) => {
    const id = `drive-${drive.device}`;
    const name = field(id, "Folder name", { maxLength: 16, value: (drive.label || (drive.device.length > 4 ? "games" : "games2")).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^[^a-z]+|-+$/g, "").slice(0, 16) || "games2" });
    const change = el("input", { type: "checkbox", id: `${id}-write`, checked: true });
    const add = (prepare) => () => {
      if (prepare && !confirm(`Prepare ${drive.model} (${size(drive.size)}, ${drive.device}) for RetroLink? This formats the disk, and anything on it is lost. RetroLink reads it first and stops if it finds something, which can take a while.`)) return;
      return startJob("drive_add", { device: drive.device, name: name.input.value.trim(), writable: change.checked, prepare });
    };
    return el("div", { class: "item" }, el("h3", {}, drive.label || drive.model), el("p", { class: "soft" }, `${size(drive.size)}, ${drive.device}, ${{ ready: `${drive.fstype}, has a filesystem`, empty: "looks empty", unknown: "contents not recognised" }[drive.state]}`),
      drive.state === "unknown" ? el("p", { class: "note" }, icon("info"), "There is something on this disk that RetroLink can't read. It may be from an Atari, Amiga or another system, so it is left alone.")
        : el("div", {}, name.node, drive.state === "ready" ? el("label", { class: "check", for: `${id}-write` }, change, "Let devices change files on it") : "", drive.state === "ready" ? button("Add This Drive", add(false)) : button("Prepare and Add", add(true))));
  };
  return el("section", { class: "card", id: "drives-card" }, el("h2", {}, icon("drive"), "Add a Drive"), el("p", { class: "soft" }, "Plug in a USB drive or add a disk to the server, and it appears here. It becomes a folder under 'drives' that you can share."),
    !free ? loading() : free.length ? free.map(row) : el("p", {}, "No unused drives found."), el("div", { class: "buttons" }, button("Look Again", refresh, "quiet")));
}

function storagePage() {
  const disk = data.disk;
  const usage = store?.usage;
  const drives = store?.drives || [];
  const volumes = store?.volumes || [];
  const bad = drives.some((drive) => drive.health === "failing");
  const virtual = (drive) => /qemu|virtual|vmware|vbox/i.test(drive.model || "") || /^(vd|xvd)/.test(drive.name || "");
  const known = drives.filter((drive) => ["healthy", "failing"].includes(drive.health));
  const state = bad ? pill("failed", "Failing") : known.length ? pill("running", "Healthy") : !store?.drives ? el("small", {}, "Checking…") : !store.can_check ? el("small", {}, "Not checked") : el("small", {}, drives.every(virtual) ? "Virtual disk" : "No sensor");
  const healthPill = (drive) => ({ healthy: pill("running", "Healthy"), failing: pill("failed", "Failing") })[drive.health] || el("span", { class: "soft", title: virtual(drive) ? "The computer that runs this virtual machine looks after the real drive" : "" }, virtual(drive) ? "Virtual disk" : drive.health === "not supported" ? "No sensor" : capital(drive.health));
  const check = store && !store.can_check ? button("Turn on Health Checks", () => startJob("check_drives", {}), "quiet") : "";
  return [
    heading("storage", "Storage & Drives", "", el("div", { class: "buttons" }, el("a", { class: "button quiet", href: "#storage/drives" }, icon("plus"), "Add a Drive"), el("a", { class: "button", href: "#storage/nas" }, icon("plus"), "Connect a NAS"))),
    el("div", { class: "storage-top" }, capacity(disk, usage),
      el("div", { class: "stack" }, tile("drive", "Available", disk ? size(disk.free) : "–"), tile("health", "Health", state), tile("services", "Mounted Volumes", store ? volumes.length + data.nas.filter((nas) => nas.connected).length : "…")),
      card("health", "Disk Usage by Platform", usage ? Object.keys(usage.platforms).length ? Object.entries(usage.platforms).map(([name, bytes]) => {
        const total = usage.folders.roms || 1;
        return el("div", { class: "platform" }, el("span", {}, MAKERS[name] || capital(name)), bar(bytes / total, "teal"), el("span", { class: "mono" }, `${size(bytes)} (${Math.round(bytes / total * 100)}%)`));
      }) : el("p", { class: "soft" }, "No games stored here yet. Games on a NAS are not counted.") : el("p", { class: "soft" }, "Measuring…"),
        usage ? el("div", { class: "row soft" }, el("span", {}, `Measured ${when(usage.time)}`), button("Measure Again", async () => { await call("measure"); await new Promise((resolve) => setTimeout(resolve, 2500)); await refresh(); }, "quiet")) : "")),
    card("drive", "Physical Drives", drives.length ? table(["Drive", "Capacity", "Mounted at", "Filesystem", "Health", "Temperature"], drives.map((drive) => el("tr", {}, cells(
      el("span", { class: "device" }, pixels(drive.spins ? "hdd" : "ssd"), el("span", {}, el("strong", {}, drive.model || drive.name), el("small", {}, `${drive.spins ? "Hard disk" : "SSD or virtual disk"}, ${drive.name}`))),
      size(drive.size), el("span", { class: "mono" }, drive.mounts.join("\n") || "Not mounted"), el("span", { class: "mono" }, drive.filesystems.join(", ") || "None"), healthPill(drive), drive.temperature ? `${drive.temperature} °C` : "–"))), "drives") : el("p", { class: "soft" }, store?.drives ? "No physical drives found." : "Looking…"), check),
    connectionsCard(),
    driveAdder(),
    card("shares", "Volumes & Mount Points", table(["Mount Point", "Used", "Total", "Filesystem", "Status"], [...volumes.map((volume) => el("tr", {}, cells(el("strong", { class: "mono" }, volume.target), `${size(volume.used)} (${Math.round(volume.used / volume.size * 100)}%)`, size(volume.size), el("span", { class: "mono" }, volume.fstype), pill("running", "Mounted")))),
      ...data.nas.map((nas) => el("tr", {}, cells(el("strong", { class: "mono" }, `${data.storage}/nas/${nas.name}`), "On the NAS", "–", el("span", { class: "mono" }, "SMB"), nas.connected ? pill("running", "Mounted") : pill("stopped", "Mounts when used"))))], "drives")),
    el("section", { class: "card", id: "nas-card" }, el("h2", {}, icon("network"), "Games on Another NAS"), el("p", { class: "soft" }, "Use the games you already keep on your NAS, without copying them."), data.nas.map((nas) => el("div", { class: "item" }, nasRow(nas))), el("div", { class: "item" }, nasConnect())),
  ];
}

function capacity(disk, usage) {
  if (!disk) return card("storage", "Total Capacity", el("p", { class: "warn" }, icon("warning"), `${data.storage} is missing. Is the drive plugged in?`));
  const folders = usage?.folders || {};
  const parts = PARTS.map(([name, colour, names]) => [name, colour, names.reduce((sum, key) => sum + (folders[key] || 0), 0)]).filter(([, , bytes]) => bytes > 0);
  const counted = parts.reduce((sum, [, , bytes]) => sum + bytes, 0);
  parts.push([usage ? "Everything else on this drive" : "Used", "slate", Math.max(0, disk.used - counted)], ["Free", "grey", disk.free]);
  const share = (bytes) => bytes / disk.total * 100;
  return card("storage", "Total Capacity", el("p", { class: "big huge" }, size(disk.used), el("small", {}, ` used / ${size(disk.total)}`)),
    el("div", { class: "segments" }, parts.map(([name, colour, bytes]) => el("div", { class: colour, title: `${name}: ${size(bytes)}`, style: { width: `${share(bytes)}%` } }, share(bytes) > 18 ? [el("b", {}, name.split(" ")[0]), el("span", {}, size(bytes))] : ""))),
    el("ul", { class: "key" }, parts.map(([name, colour, bytes]) => el("li", {}, el("i", { class: colour }), name, el("span", { class: "mono" }, `${size(bytes)} (${share(bytes) < 0.1 && bytes ? "<0.1" : share(bytes).toFixed(1)}%)`)))));
}

/* -- network ---------------------------------------------------------------- */

let results = null;         // of the last diagnostics


function networkPage() {
  const net = more.network;
  const near = live.devices.filter((device) => device.online).concat(live.devices.filter((device) => !device.online && device.name)).slice(0, 5);
  const fact = (name, value) => el("div", {}, el("dt", {}, name), el("dd", { class: "mono" }, value));
  const main_ = net?.interfaces.find((item) => item.addresses.some((address) => address.startsWith(`${data.ip}/`)));
  const missing = data.services.filter((service) => !installed().includes(service));
  const diagnose = async () => {
    showJob(await call("diagnose"));
    const job = await finishJob();
    if (job.status !== "done") return;
    results = job.result;
    closeJob();
    draw();
  };
  const run = button("Run Diagnostics", diagnose);
  run.prepend(icon("play"));
  return [
    heading("network", "Network", "Addresses, devices and open ports", run),
    results ? card("health", results.every((item) => item.good) ? "Diagnostics: no problems found" : "Diagnostics", el("div", { class: "checks" }, results.map((item) => el("p", {}, el("span", { class: `act ${item.good ? "written" : "failed"}` }, icon(item.good ? "check" : "cross"), el("strong", {}, item.name)), el("span", {}, item.text))))) : "",
    el("div", { class: "split wide-left" },
      card("devices", "Local Network", el("div", { class: "map" },
        el("div", { class: "node" }, el("span", { class: "generic" }, icon("router")), el("p", {}, el("strong", {}, "Router"), el("span", { class: "mono" }, net ? net.gateway || "Not found" : "…"))),
        el("div", { class: "wire" }),
        el("div", { class: "node server" }, el("span", { class: "hub" }, el("img", { src: "/icon.svg", alt: "" })), el("p", {}, el("strong", {}, data.hostname), el("span", { class: "mono" }, data.ip), pill("running", "Online"))),
        near.length ? el("div", { class: "branches" }, near.map((device) => el("a", { href: `#devices/${idOf(device)}`, class: device.online ? "" : "away asleep" }, el("span", { class: "photo" }, picture(looksLike(device), device.kind === "windows" ? "oldwindows" : undefined)), el("strong", {}, deviceName(device)), el("span", { class: "mono" }, device.online ? device.ip || "No IP address" : "Offline")))) : el("p", { class: "soft" }, "Devices appear here when they connect."))),
      card("network", "Interfaces", net ? net.interfaces.map((item) => el("div", {}, el("p", { class: `interface ${item === main_ ? "chosen" : ""}` }, el("span", { class: `dot plain ${item.up ? "good" : "off"}` }, item.name)),
        el("dl", {}, fact("Type", `${item.wireless ? "Wi-Fi" : "Ethernet"}${item.speed ? ` (${item.speed >= 1000 ? `${item.speed / 1000} Gbit/s` : `${item.speed} Mbit/s`})` : ""}`), fact("IP Address", item.addresses.join("\n") || "None"), item === main_ ? [fact("Gateway", net.gateway || "None"), fact("DNS", net.dns.join(", ") || "None")] : "", fact("Hardware Address", item.mac), el("div", {}, el("dt", {}, "Link"), el("dd", {}, item.up ? pill("running", "Up") : pill("stopped", "Down")))))) : loading())),
    el("div", { class: "split wide-left" },
      card("services", "Listening Services", table(["Service", "Protocol", "Ports", "Status"], [...installed().sort((a, b) => (statusOf(b) === "running") - (statusOf(a) === "running")).map((service) => el("tr", {}, cells([el("a", { href: `#services/${service.id}` }, service.title), statusOf(service) !== "running" && net?.stopped?.[service.id] ? el("small", { class: "soft" }, net.stopped[service.id]) : ""], service.protocol, el("span", { class: "mono" }, service.ports.join(", ")), pill(statusOf(service))))),
        el("tr", {}, cells("This Web App", "HTTP", el("span", { class: "mono" }, `${location.port || 80}/tcp`), pill("running"))),
        ...(missing.length ? [el("tr", { class: "group" }, el("th", { colSpan: 4, scope: "colgroup" }, `Not Installed (${missing.length})`)), ...missing.map((service) => {
          const install = button("Install", () => startJob("install", { service: service.id, settings: {} }), "quiet");
          install.setAttribute("aria-label", `Install ${service.title}`);
          return el("tr", {}, cells(el("a", { href: `#services/${service.id}` }, service.title), service.protocol, el("span", { class: "mono" }, service.ports.join(", ")), install));
        })] : [])], "ports")),
      card("shield", "Legacy Network Security", el("div", { class: "warn" }, icon("warning"), el("div", {}, el("strong", {}, "Trusted Home Network Only"), el("p", {}, "Old protocols such as SMB1, FTP and AFP are easy to attack. Every device on your network can reach these ports. Never forward them to the internet."))), riskSwitches())),
  ];
}

/* -- logs ------------------------------------------------------------------- */

const logView = { hours: 24, level: "", search: "", page: 0, chosen: null };
const PER_PAGE = 20;

function logsPage(source) {
  const sources = [["", "All sources"], ...installed().map((service) => [service.id, service.title]), ["activity", "Activity"], ["retrolink", "RetroLink"], ["web", "Web app"]];
  const titles = Object.fromEntries(sources.map(([id, title]) => [id, title]));
  const area = el("div", {});
  const level = field("log-level", "Level", {}, [["", "All levels"], ["info", "Info"], ["warning", "Warnings"], ["error", "Errors"]]);
  const fill = () => {
    const all = (more.logs || []).filter((entry) => !source || entry.source === titles[source]);
    const shown = all.filter((entry) => (!logView.level || entry.level === logView.level) && entry.text.toLowerCase().includes(logView.search.toLowerCase()));
    const pages = Math.max(1, Math.ceil(shown.length / PER_PAGE));
    logView.page = Math.min(logView.page, pages - 1);
    const from = logView.page * PER_PAGE;
    const part = shown.slice(from, from + PER_PAGE);
    const same = (entry) => logView.chosen && entry.time === logView.chosen.time && entry.text === logView.chosen.text;
    const go = (page) => () => { logView.page = page; fill(); };
    const turn = (text, page, label) => { const node = button(text, go(page), "quiet"); node.disabled = page < 0 || page >= pages; node.setAttribute("aria-label", label); return node; };
    const count = (level) => all.filter((entry) => entry.level === level).length;
    /* The three boxes filter the list. Clicking the active one again shows everything */
    const filter = (wanted, box) => {
      const pick = () => { logView.level = logView.level === wanted ? "" : wanted; logView.page = 0; logView.chosen = null; level.input.value = logView.level; fill(); area.querySelector(".pick[aria-pressed=true]")?.focus(); };
      box.classList.add("pick");
      box.tabIndex = 0;
      box.setAttribute("role", "button");
      box.setAttribute("aria-pressed", String(logView.level === wanted));
      box.addEventListener("click", pick);
      box.addEventListener("keydown", (event) => { if (["Enter", " "].includes(event.key)) { event.preventDefault(); pick(); } });
      return box;
    };
    area.replaceChildren(el("div", { class: logView.chosen ? "with-panel" : "whole" }, el("div", {},
      el("div", { class: "tiles" }, filter("", tile("info", "Events", `${all.length}${more.logs?.length >= 1000 ? "+" : ""}`)), filter("warning", tile("warning", "Warnings", el("span", { class: count("warning") ? "amber" : "" }, count("warning")))), filter("error", tile("cross", "Errors", el("span", { class: count("error") ? "bad" : "" }, count("error"))))),
      el("section", { class: "card flush" }, more.logs ? part.length ? table(["Time", "Level", "Source", "Message"], part.map((entry) => el("tr", { class: same(entry) ? "chosen" : "", onclick: () => { logView.chosen = same(entry) ? null : entry; fill(); } }, cells(
        el("span", { class: "mono" }, new Date(entry.time * 1000).toLocaleString()), levelPill(entry.level), entry.source, el("button", { type: "button", class: "plain mono" }, entry.text.length > 160 ? `${entry.text.slice(0, 160)}…` : entry.text)))), "services logs") : el("p", { class: "soft empty" }, "Nothing matches.") : loading()),
      el("div", { class: "row" }, el("span", { class: "dot good plain" }, "Live updates"), el("span", {}, shown.length ? `Showing ${from + 1} to ${from + part.length} of ${shown.length}` : ""), el("div", { class: "buttons" }, turn("‹", logView.page - 1, "Newer"), el("span", {}, `${logView.page + 1} / ${pages}`), turn("›", logView.page + 1, "Older")))),
      logView.chosen ? logPanel(logView.chosen, fill) : ""));
  };
  logsPage.fill = fill;
  fill();
  const period = field("log-hours", "Period", {}, [["1", "Last hour"], ["24", "Last 24 hours"], ["168", "Last 7 days"], ["720", "Last 30 days"]]);
  period.input.value = String(logView.hours);
  period.input.addEventListener("change", () => attempt(period.input, async () => { logView.hours = Number(period.input.value); logView.page = 0; more.logs = await call("log_entries", { hours: logView.hours }); fill(); }));
  const from = field("log-source", "Source", {}, sources);
  from.input.value = source in titles ? source : "";
  from.input.addEventListener("change", () => { logView.page = 0; logView.chosen = null; location.hash = from.input.value ? `#logs/${from.input.value}` : "#logs"; });
  level.input.value = logView.level;
  level.input.addEventListener("change", () => { logView.level = level.input.value; logView.page = 0; fill(); });
  const search = el("input", { type: "search", id: "log-search", placeholder: "Search logs…", value: logView.search, "aria-label": "Search logs", oninput: () => { logView.search = search.value; logView.page = 0; fill(); } });
  const save = button("Export Logs", async () => {
    const lines = (more.logs || []).filter((entry) => !source || entry.source === titles[source]).map((entry) => `${new Date(entry.time * 1000).toISOString()}  ${entry.level.padEnd(7)}  ${entry.source}  ${entry.text}`);
    download("retrolink-logs.txt", `${lines.join("\n")}\n`);
  });
  save.prepend(icon("down"));
  const clear = button("Clear Logs", async () => {
    if (!confirm("Clear all events, warnings and errors from this list? You can bring them back.")) return;
    await call("log_clear", { cleared: true });
    Object.assign(logView, { chosen: null, page: 0, level: "" });
    await refresh();
  }, "quiet");
  const restore = data.logs_cleared ? button("Show Cleared", async () => { await call("log_clear", { cleared: false }); await refresh(); }, "quiet") : "";
  return [heading("logs", "System Logs", "What RetroLink and its services report"), el("div", { class: "toolbar" }, period.node, from.node, level.node, el("div", { class: "search" }, icon("search"), search), el("div", { class: "buttons" }, restore, clear, save)), area];
}

const levelPill = (level) => pill({ info: "running", warning: "unknown", error: "failed" }[level], capital(level));

function logPanel(entry, fill) {
  const close = button("Close", () => { logView.chosen = null; fill(); }, "quiet");
  const near = more.logs.filter((other) => other !== entry && other.source === entry.source && Math.abs(other.time - entry.time) < 300 && other.text !== entry.text).slice(0, 5);
  const service = data.services.find((item) => item.title === entry.source);
  return el("aside", { class: "card panel", id: "panel", "aria-label": "Event Details" }, el("h2", {}, icon("info"), "Event Details"),
    el("dl", {}, el("div", {}, el("dt", {}, "Time"), el("dd", { class: "mono" }, new Date(entry.time * 1000).toLocaleString())), el("div", {}, el("dt", {}, "Level"), el("dd", {}, levelPill(entry.level))), el("div", {}, el("dt", {}, "Source"), el("dd", {}, service ? el("a", { href: `#services/${service.id}` }, entry.source) : entry.source))),
    el("h3", {}, "Message"), el("pre", { class: "wrap" }, entry.text),
    near.length ? [el("h3", {}, "Around the Same Time"), near.map((other) => el("p", { class: "near" }, el("span", { class: "mono" }, new Date(other.time * 1000).toLocaleTimeString()), el("br"), other.text.slice(0, 200)))] : "",
    el("div", { class: "buttons end" }, close));
}

function download(name, content, type = "text/plain") {
  const url = URL.createObjectURL(new Blob([content], { type }));
  el("a", { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

/* -- settings --------------------------------------------------------------- */

const SECTIONS = { general: ["settings", "General"], access: ["clients", "Users & Access"], security: ["shield", "Security"], updates: ["restart", "Updates"], backup: ["storage", "Backup & Restore"] };
let updates = null;         // package names, once checked

function settingsPage(section) {
  const chosen = Object.hasOwn(SECTIONS, section) ? section : "general";
  const menu = el("nav", { class: "submenu", "aria-label": "Settings" }, Object.entries(SECTIONS).map(([id, [name, title]]) => {
    const node = el("a", { href: `#settings/${id}` }, icon(name), title);
    if (id === chosen) node.setAttribute("aria-current", "page");
    return node;
  }));
  const content = { general: generalSettings, access: accessSettings, security: securitySettings, updates: updateSettings, backup: backupSettings }[chosen]();
  return [heading("settings", "Settings", "System, access and administration"), el("div", { class: "settings" }, menu, el("div", {}, content), systemCard())];
}

function systemCard() {
  const system = more.system;
  const fact = (name, value) => el("div", {}, el("dt", {}, name), el("dd", { class: "mono" }, value));
  const restart = async () => {
    if (!confirm("Restart the server? Devices are disconnected for about a minute.")) return;
    await startJob("restart", {});
  };
  const check = button("Check Updates", async () => { location.hash = "#settings/updates"; await checkUpdates(); }, "quiet");
  check.prepend(icon("down"));
  const save = button("Back Up Settings", saveBackup, "quiet");
  save.prepend(icon("storage"));
  const power = button("Restart Server", restart);
  power.prepend(icon("power"));
  return el("div", { class: "stack" }, card("info", "System Information", el("div", { class: "about" }, el("img", { src: "/logo.svg", alt: "RetroLink" })),
    system ? el("dl", {}, fact("RetroLink", system.version), fact("System", system.os), fact("Processor", `${system.cpu} (${plural(system.cores, "core")})`), fact("Kernel", system.kernel)) : loading()),
  card("power", "System Actions", system?.restart_needed ? el("p", { class: "warn" }, icon("warning"), "Restart the server to finish an update.") : "", el("div", { class: "actions" }, check, save, power)));
}

/* Which drive keeps the games, and which keeps everything else */
function placesCard() {
  const drives = store?.connections?.filter((item) => item.kind === "drive"), places = Object.entries(data.places);
  const holds = (item) => item.connected && item.writable && ["ext4", "ext3", "ext2", "xfs", "btrfs", "f2fs"].includes(item.how);
  const row = (games, title, path_, about) => {
    const now = games ? data.places.roms || "" : places.find(([folder]) => folder !== "roms")?.[1] || "";
    const id = games ? "place-games" : "place-main";
    const names = [["", "This server"], ...(drives || []).filter((item) => holds(item) || item.name === now).map((item) => [item.name, `${item.name} (${item.from}${item.space ? `, ${size(item.space.free)} free` : ""})`])];
    const select = el("select", { id }, names.map(([value, text]) => el("option", { value, selected: value === now }, text)));
    const move = button("Move", async () => {
      const to = select.selectedOptions[0].textContent;
      if (!confirm(`Move ${games ? "your games" : "everything except your games"} to ${to}?\n\nRetroLink copies the files, compares every one, and only then removes them from where they are now. This can take hours for a big collection. Sharing stops for about a minute at the end. The folder keeps its name, so your devices need no changes.`)) return select.focus();
      await startJob("folder_move", { games, drive: select.value });
    });
    move.disabled = true;
    select.addEventListener("change", () => { move.disabled = select.value === now; });
    return el("div", { class: "place" }, el("label", { for: id }, title), el("p", { class: "soft" }, about, " ", el("span", { class: "mono" }, path_)), el("div", { class: "row" }, select, move));
  };
  const unfit = (drives || []).filter((item) => !holds(item));
  return card("storage", "Default Storage",
    row(false, "Main folder", data.storage, "Saves, backups, DOS files and everything else."),
    row(true, "Games folder", `${data.storage}/roms`, "Your games, sorted by system."),
    !drives ? el("p", { class: "soft" }, "Looking for drives…") : !drives.length ? el("p", { class: "soft" }, "To keep them on another drive, ", el("a", { href: "#storage" }, "add a drive"), " first.") : "",
    unfit.length ? el("p", { class: "soft" }, `${unfit.map((item) => item.name).join(", ")} can't be chosen. It has to be connected, writable and in a Linux format such as ext4.`) : "",
    data.nas.length ? el("p", { class: "soft" }, "Games on your NAS stay there. Choose them for each machine in the ", el("a", { href: "#setup" }, "Setup Guide"), ".") : "");
}

function generalSettings() {
  const system = more.system;
  if (!system || !more.zones) return loading();
  const name = field("set-name", "Server name", { value: data.hostname, maxLength: 15 });
  const zone = field("set-zone", "Time zone", {}, more.zones.map((item) => [item, item.replaceAll("_", " ")]));
  if (system.timezone === "Etc/UTC") system.timezone = "UTC";
  zone.input.value = system.timezone;
  const port = field("set-port", "Web app port", { type: "number", min: 1024, max: 65535, value: system.port });
  const compact = el("input", { type: "checkbox", id: "set-compact", checked: document.body.classList.contains("compact"), onchange: () => { localStorage.setItem("compact", compact.checked ? "1" : ""); applyLook(); } });
  const crt = el("input", { type: "checkbox", id: "set-crt", checked: localStorage.getItem("crt") === "1", onchange: () => { localStorage.setItem("crt", crt.checked ? "1" : ""); applyLook(); } });
  const intro = el("input", { type: "checkbox", id: "set-startup", checked: startUpOn(), onchange: () => localStorage.setItem("startup", intro.checked ? "" : "off") });
  const submit = el("button", {}, "Save Changes");
  const own = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const suggest = own && own !== system.timezone && more.zones.includes(own) ? button(`Use ${own.replaceAll("_", " ")}`, async () => { zone.input.value = own; }, "quiet") : "";
  const save = async () => {
    const wanted = Number(port.input.value);
    showJob(await call("system_save", { hostname: name.input.value.trim(), timezone: zone.input.value, port: wanted }));
    if (wanted !== system.port) {
      setTimeout(() => { location.port = wanted; }, 4000);
      return;
    }
    await finishJob();
    await refresh();
  };
  return [
    el("form", { onsubmit: (event) => { event.preventDefault(); attempt(submit, save); } },
      card("services", "System Identity", el("div", { class: "fields" }, name.node, zone.node, suggest), el("p", { class: "soft" }, "The name is what devices see on the network. Logs and file dates use the time zone.")),
      card("network", "Network Access", el("div", { class: "fields" }, port.node), el("p", { class: "soft" }, "The web app uses plain HTTP, so only use it on a network you trust.")), submit),
    placesCard(),
    card("devices", "Appearance", el("label", { class: "check", for: "set-compact" }, compact, el("span", {}, "Compact interface", el("small", { class: "block" }, "A denser layout"))), el("label", { class: "check", for: "set-crt" }, crt, el("span", {}, "CRT mode", el("small", { class: "block" }, "Scanlines, a soft glow and the rounded corners of an old monitor. It doesn't flicker"))), el("label", { class: "check", for: "set-startup" }, intro, el("span", {}, "Start-up screen", el("small", { class: "block" }, "An old PC's memory count and checks, once each time you open RetroLink"))), el("div", { class: "buttons" }, button("Play the Start-up Screen", () => startUp(true), "quiet", "play")), el("p", { class: "soft" }, "These apply to this browser only.")),
  ];
}

/* What was just saved, shown until the page is left */
let saved = null;
window.addEventListener("hashchange", () => { saved = null; });
const changedAt = (time) => time ? el("span", { title: new Date(time * 1000).toLocaleString() }, new Date(time * 1000).toLocaleString([], { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }), el("small", { class: "soft ago" }, Date.now() / 1000 - time < 86400 ? when(time) : "")) : el("span", { class: "soft" }, "Not recorded");
const savedNote = (kind) => saved?.kind === kind ? el("p", { class: "saved", role: "status" }, icon("check"), saved.text) : "";

function accessSettings() {
  const you = data.signed_in;
  const remove = (user, web) => button("Remove", async () => {
    if (!confirm(web ? `Remove '${user.name}' from this web app?` : `Remove '${user.name}'? Devices using it are disconnected. Its files stay.`)) return;
    saved = null;
    if (!web) return startJob("share_user_remove", { user: user.name });
    await call("web_user_remove", { user: user.name });
    saved = { kind: "web", text: `'${user.name}' can no longer sign in here.` };
    await refresh();
  }, "danger small");
  const name = (user, extra) => el("td", {}, el("strong", {}, user.name), extra ? el("span", { class: "chip" }, extra) : "");
  const actions = (...items) => el("td", {}, el("div", { class: "buttons end" }, items));
  return card("clients", "Users & Access",
    el("section", { class: "people" }, el("div", { class: "people-head" }, el("h3", {}, "Share Sign-ins"), button("Add User", () => signIn("share"), "small")),
      el("p", { class: "soft" }, "For your devices: Windows, Macs, FTP and consoles that ask for a name and password."), savedNote("share"),
      table(["User", "Access", "Password Changed", ""], data.share_users.map((user) => el("tr", {}, name(user, user.main ? "Main" : ""), cells(user.writable ? "Full" : "Read only",
        user.ready ? changedAt(user.time) : el("span", { class: "warn-text" }, "Set a password")), actions(button("Change", () => signIn("share", user), "quiet small"), user.main ? "" : remove(user, false)))), "people-table")),
    el("section", { class: "people" }, el("div", { class: "people-head" }, el("h3", {}, "Web App Sign-ins"), button("Add User", () => signIn("web"), "small")),
      el("p", { class: "soft" }, "For this web app. Everyone here can change everything, including these users."), savedNote("web"),
      table(["User", "Password Changed", ""], data.web_users.map((user) => el("tr", {}, name(user, user.name === you ? "You" : user.main ? "Main" : ""), cells(changedAt(user.time)),
        actions(button("Change", () => signIn("web", user), "quiet small"), user.main || user.name === you ? "" : remove(user, true)))), "people-table")),
    el("div", { class: "buttons end" }, button("Sign Out", leave, "quiet"), button("Sign Out Everyone", async () => { await call("sign_out_everyone"); showLogin(); }, "danger")));
}

/* Adds or changes one sign-in, for devices ("share") or for this web app ("web") */
function signIn(kind, user = null) {
  const web = kind === "web", you = web && user?.name === data.signed_in, box = el("dialog", { class: "card narrow" });
  const keeps = user && (you || !web && !user.main);
  const who = field("who", "User name", { value: user?.name || "", autocomplete: "off", autocapitalize: "none", maxLength: 32, readOnly: Boolean(user) && !you && !(user.main && !web) });
  const access = field("may", "Access", {}, [["yes", "Full: open and change files"], ["no", "Read only: open files"]]);
  access.input.value = user && !user.writable ? "no" : "yes";
  const first = field("new-one", keeps ? "New password (empty to keep)" : "New password", { type: "password", autocomplete: "new-password", required: !keeps });
  const second = field("new-again", "Type it again", { type: "password", autocomplete: "new-password", required: !keeps });
  const current = field("current", "Your current password", { type: "password", autocomplete: "current-password" });
  const problem = el("p", { class: "error", role: "alert", hidden: true }), save = el("button", {}, user ? "Save" : "Add User");
  const send = async () => {
    const name = who.input.value.trim(), password = first.input.value;
    if (password !== second.input.value) throw new Error("The passwords don't match.");
    if (you) {
      await call("web_login", { current: current.input.value, user: name, password });
      box.close();
      return showLogin();
    }
    if (web) await call(user ? "web_user_password" : "web_user_add", { current: current.input.value, user: name, password });
    else if (!user?.main) await call("share_user_save", { user: name, password, writable: access.input.value === "yes" });
    else if (name === user.name) await call("share_password", { password });
    else {
      box.close();
      saved = null;
      return startJob("share_login", { user: name, password });
    }
    const time = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    saved = { kind, text: !user ? `'${name}' was added at ${time} and can sign in now.` : password ? `The new password for '${name}' was saved at ${time}. ${web ? "They need it the next time they sign in." : "Enter it on your devices the next time they connect."}` : `'${name}' was saved at ${time}.` };
    box.close();
    await refresh();
  };
  const title = user ? `Change ${user.name}` : web ? "Add a Web App User" : "Add a Share User";
  box.append(el("form", { onsubmit: async (event) => {
    event.preventDefault();
    save.disabled = true;
    problem.hidden = true;
    try { await send(); } catch (error) { problem.textContent = error.message; problem.hidden = false; }
    save.disabled = false;
  } }, el("h2", {}, icon("clients"), title),
  el("p", { class: "soft" }, web ? `Use 10 characters or more. ${you ? "Saving signs you out, so you can sign in with the new details." : "Everyone here can change everything."}` : "Use 6 characters or more, but 8 or fewer if you have very old Macs. Don't use one of your web app passwords."),
  el("div", { class: "fields" }, who.node, web || user?.main ? "" : access.node, first.node, second.node, web ? current.node : ""),
  problem, el("div", { class: "buttons end" }, save, button("Cancel", () => box.close(), "quiet"))));
  box.setAttribute("aria-label", title);
  box.addEventListener("close", () => box.remove());
  window.addEventListener("hashchange", () => box.close(), { once: true });
  document.body.append(box);
  box.showModal();
}

/* Everything that is less protected, each with its own switch: [safe, name, text, link, [label, on, action]] */
function risks() {
  const on = (id, key) => data.services.find((service) => service.id === id && service.installed)?.settings.find((setting) => setting.key === key)?.value === true;
  const set = (service, settings) => () => startJob("install", { service, settings });
  const has = (id) => data.services.some((service) => service.id === id && service.installed);
  return [
    has("samba") && [!on("samba", "legacy"), "SMB1", on("samba", "legacy") ? "On, for old devices. Turn it off if you don't need it." : "Off", "services/samba", ["SMB1", on("samba", "legacy"), set("samba", { legacy: !on("samba", "legacy") })]],
    has("samba") && has("netatalk") && on("netatalk", "guest") && [true, "Mac Guests", "Can open files without a password, but not change them.", "services/netatalk", ["Mac Guests", true, set("netatalk", { guest: false })]],
    has("netatalk") && [!on("netatalk", "legacy") && !on("netatalk", "appletalk"), "Old Mac Logins", on("netatalk", "legacy") || on("netatalk", "appletalk") ? "On. Old Macs send the share password unprotected." : "Off", "services/netatalk", ["Old Mac Logins", on("netatalk", "legacy") || on("netatalk", "appletalk"), set("netatalk", on("netatalk", "legacy") || on("netatalk", "appletalk") ? { legacy: false, appletalk: false } : { legacy: true, appletalk: true })]],
    has("ftp") && [!running("ftp"), "FTP", running("ftp") ? "On. It sends the share password unprotected." : "Off", "services/ftp", ["FTP", running("ftp"), () => startJob("control", { service: "ftp", action: running("ftp") ? "stop" : "start" })]],
    ...[["webfiles", "Web Downloads"], ["gopher", "Gopher"]].map(([id, name]) => has(id) && [!running(id), name, running(id) ? "On. Any device can read your files, but not change them." : "Off", `services/${id}`, [name, running(id), () => startJob("control", { service: id, action: running(id) ? "stop" : "start" })]]),
    has("etherdfs") && [on("etherdfs", "read_only"), "DOS PCs can change files", on("etherdfs", "read_only") ? "No, the DOS drive is read-only." : "Yes. The DOS drive has no password, so any device on your network could too.", "services/etherdfs", ["DOS PCs can change files", !on("etherdfs", "read_only"), set("etherdfs", { read_only: !on("etherdfs", "read_only") })]],
    ...[["udpfs", "PS2"], ["ps3netsrv", "PS3"], ["tnfs", "8-bit computers"], ["nfs", "NFS devices"]].map(([id, name]) => has(id) && [!on(id, "writable"), `${name} can change files`, on(id, "writable") ? "Yes. There is no password, so any device could too." : "No, read-only.", `services/${id}`, [`${name} can change files`, on(id, "writable"), set(id, { writable: !on(id, "writable") })]]),
    ...data.nas.map((nas) => [!nas.writable, nasName(nas.name), nas.writable ? "Devices can change files on it." : "Read-only", "storage/nas"]),
    [false, "This Web App", "Uses plain HTTP, so others on your network could see what you do here.", "settings/access"],
  ].filter(Boolean);
}

function riskSwitches() {
  const old = risks().filter((item) => ["SMB1", "Old Mac Logins", "FTP"].includes(item[1]) && item[4]);
  const active = old.filter((item) => item[4][1]);
  const all = () => {
    if (confirm("Turn off SMB1, old Mac logins and FTP? Older computers can't connect until you turn them on again.")) return startJob("old_protocols_off", {});
  };
  return old.length ? [el("div", { class: "risk" }, old.map(([, name, , , control]) => el("div", { class: "row proto" }, el("div", {}, el("strong", {}, name === "Old Mac Logins" ? "AFP for Old Macs" : name), el("small", { class: "block" }, control[1] ? "On" : "Off")), toggle(control[1], control[0], control[2])))),
    active.length ? button("Turn All of These Off", all, "danger") : el("p", { class: "dot good" }, "All old protocols are off"), el("p", { class: "below" }, el("a", { href: "#settings/security" }, "More Security Settings"))] : "";
}

function securitySettings() {
  const items = risks();
  return card("shield", "Security", el("p", { class: "soft" }, "Old devices need old protocols. This shows what is less protected, so you can decide."), el("div", { class: "checks" }, items.map(([good, name, text, href, control]) => el("p", {}, el("span", { class: `act ${good ? "written" : "caution"}` }, icon(good ? "check" : "warning"), el("a", { href: `#${href}` }, name)), el("span", {}, text), control ? toggle(control[1], control[0], control[2]) : el("span", {})))));
}

async function checkUpdates() {
  showJob(await call("updates"));
  const job = await finishJob();
  if (job.status !== "done") return;
  updates = job.result;
  closeJob();
  draw();
}

const updateSettings = () => card("restart", "Updates", el("h3", {}, "Debian and the Services"),
  updates === null ? el("p", { class: "soft" }, "Not checked yet.") : updates.length ? [el("p", {}, `${plural(updates.length, "update")} ready to install:`), el("p", { class: "mono" }, updates.join(", "))] : el("p", { class: "dot good" }, "Everything is up to date."),
  el("div", { class: "buttons" }, button("Check Now", checkUpdates, updates?.length ? "quiet" : ""), updates?.length ? button("Install Updates", async () => { await startJob("updates_install", {}); updates = null; }) : ""),
  el("h3", {}, "RetroLink"),
  live.update.newer ? el("p", { class: "dot good" }, el("span", {}, `Version ${live.update.newer} is available. You have ${data.version}. `, el("a", { href: "https://github.com/freemchr/retrolink/releases", target: "_blank", rel: "noopener noreferrer" }, "See What's New"))) : el("p", { class: live.update.checked && !live.update.failed ? "dot good" : "" }, `You have version ${data.version}. ${live.update.failed ? "GitHub could not be reached to look for a newer one." : live.update.checked ? `It is the newest (checked ${when(live.update.checked)}).` : "Not checked for a newer one yet."}`),
  el("p", {}, "RetroLink never updates itself. To update, run this over SSH. Your games and settings stay."), copyable("wget -qO- https://github.com/freemchr/retrolink/releases/latest/download/get.sh | sudo sh"),
  el("div", { class: "switch-line" }, toggle(data.update_check, "Look for new versions", async () => { await call("update_watch", { wanted: !data.update_check }); await refresh(); }), el("span", {}, "Look for new versions once a day. This only asks GitHub for the newest version number.")),
  button("Check for a New Version", async () => { await call("update_check"); await refresh(); }, "quiet"));

async function saveBackup() {
  const content = await call("backup");
  download(`retrolink-${data.hostname}-${new Date().toISOString().slice(0, 10)}.json`, JSON.stringify(content, null, 1), "application/json");
}

function backupSettings() {
  const file = el("input", { type: "file", id: "restore-file", accept: ".json,application/json", required: true });
  const submit = el("button", {}, "Restore");
  return card("storage", "Backup & Restore", el("h3", {}, "Back Up"), el("p", {}, "Saves your services, settings, layouts, shares, drives, MiSTers and device names to a file. Games, saves and passwords are not in it."), button("Download Backup", saveBackup),
    el("h3", {}, "Restore"), el("p", {}, "Adds what is in a backup. Nothing you have now is removed. Plug in your extra drives first. Afterwards, set the share password, connect any NAS again, and add any MiSTer again that has its own password."),
    el("form", { onsubmit: (event) => {
      event.preventDefault();
      attempt(submit, async () => {
        let backup;
        try { backup = JSON.parse(await file.files[0].text()); } catch { throw new Error("That file is not a RetroLink backup."); }
        if (confirm("Restore these settings?")) await startJob("restore", { backup });
      });
    } }, el("div", {}, el("label", { for: "restore-file" }, "Backup file"), file), submit));
}

const activityCard = (limit) => card("logs", "Recent Activity", live.activity.length ? table(["Time", "Event"], live.activity.slice(0, limit).map((entry) => el("tr", {}, cells(el("span", { class: "mono dot " + (entry.level === "bad" ? "bad" : "good") }, new Date(entry.time * 1000).toLocaleString()), entry.text))), "activity") : el("p", { class: "soft" }, "Nothing has happened yet."));

function applyLook() {
  document.body.classList.toggle("compact", localStorage.getItem("compact") === "1");
  applyCrt();
  document.getElementById("crt").setAttribute("aria-pressed", String(localStorage.getItem("crt") === "1"));
}

/* -- jobs ------------------------------------------------------------------- */

async function startJob(method, params) {
  showJob(await call(method, params));
  watchJob();
}

function showJob(job) {
  const running = job.status === "running";
  jobBox.hidden = false;
  document.body.classList.add("busy");
  document.getElementById("job-title").textContent = running ? `${job.title}…` : job.status === "done" ? `${job.title}: done` : job.title;
  document.getElementById("job-error").textContent = job.error;
  document.getElementById("job-error").className = "error";
  document.getElementById("job-close").hidden = running;
  const log = document.getElementById("job-log");
  log.hidden = !job.log;
  if (log.textContent !== job.log) {
    log.textContent = job.log;
    log.scrollTop = log.scrollHeight;
  }
}

/* Follows a job to its end without redrawing the page, so a half-filled form survives. */
async function finishJob() {
  polling = true;
  try {
    let job = await call("job");
    while (job.status === "running") {
      showJob(job);
      await new Promise((resolve) => setTimeout(resolve, 700));
      job = await call("job");
    }
    showJob(job);
    return job;
  } finally {
    polling = false;
  }
}

async function watchJob() {
  if (polling) return;
  polling = true;
  try {
    let job = await call("job");
    if (!job || job.status !== "running") {
      if (job && !jobBox.hidden) { showJob(job); await refresh(); }
      return;
    }
    while (job && job.status === "running") {
      showJob(job);
      await new Promise((resolve) => setTimeout(resolve, 1000));
      job = await call("job");
    }
    if (job) showJob(job);
    await refresh();
    if (job?.status === "done" && !/everything|diagnostic|update|NAS/i.test(job.title)) setTimeout(() => { if (!polling) closeJob(); }, 2500);
  } catch (error) {
    if (signedIn) showJob({ title: "Lost contact with RetroLink", status: "failed", error: error.message, log: "" });
  } finally {
    polling = false;
  }
}

/* -- pages ------------------------------------------------------------------ */

const PAGES = { overview: ["Overview", overviewPage], setup: ["Setup Guide", setupPage], services: ["Services", servicesPage], devices: ["Devices", devicesPage], shares: ["Shares", sharesPage], files: ["Files", filesPage], discs: ["Discs & Floppies", discsPage], storage: ["Storage", storagePage], network: ["Network", networkPage], logs: ["Logs", logsPage], settings: ["Settings", settingsPage] };
const LIVE = ["overview"];
const DETAILED = ["shares", "storage", "settings"];

function where() {
  const [page, item] = location.hash.slice(1).split("/").map((part) => { try { return decodeURIComponent(part); } catch { return ""; } });
  return [Object.hasOwn(PAGES, page) ? page : "overview", item || ""];
}

function drawTop(page) {
  document.title = `${PAGES[page][0]} – RetroLink`;
  document.getElementById("version").textContent = data.version;
  const notice = document.getElementById("update");
  notice.hidden = !live.update.newer;
  notice.replaceChildren(icon("restart"), el("span", {}, "Update Available"), el("b", {}, live.update.newer));
  document.getElementById("nav").replaceChildren(...Object.entries(PAGES).map(([id, [title]]) => {
    const link = el("a", { href: `#${id}` }, icon(id), title);
    if (id === page) link.setAttribute("aria-current", "page");
    return link;
  }));
  top_.replaceChildren(el("h1", {}, PAGES[page][0]), el("span", {}, icon("devices"), data.hostname), el("span", { class: "mono" }, data.ip),
    el("span", { class: `dot ${reachable ? "good live" : "bad"}` }, reachable ? "System Online" : "Can't reach RetroLink"));
}

function draw() {
  const [page, item] = where();
  const open = new Set([...main.querySelectorAll("details[open]")].map((node) => node.id));
  const focus = main.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
  drawTop(page);
  const content = [PAGES[page][1](item)].flat(3).filter(Boolean);
  main.replaceChildren(page === "overview" && !data.share_password_set ? el("p", { class: "warn" }, icon("warning"), el("span", {}, "Set the share password in ", el("a", { href: "#settings" }, "Settings"), " before you connect your devices.")) : "", ...content);
  for (const node of main.querySelectorAll("details")) if (open.has(node.id)) node.open = true;
  if (focus) [...main.querySelectorAll("a")].find((node) => node.getAttribute("href") === focus)?.focus();
}

const typing = () => main.contains(document.activeElement?.closest("form"));

/* A gentle refresh leaves the page alone when someone has started to fill in a form */
async function refresh(gentle = false) {
  [data, live] = await Promise.all([call("overview"), call("live")]);
  const [page] = where();
  if (DETAILED.includes(page)) [store, files] = await Promise.all([call("storage"), page === "shares" ? call("files") : files]);
  if (page === "shares") more.shortcuts = await call("shortcuts");
  if (page === "network") more.network = await call("network");
  if (page === "logs") more.logs = await call("log_entries", { hours: logView.hours });
  if (page === "settings") {
    more.system = await call("system");
    more.zones ||= await call("timezones");
  }
  if (data.nas.length && !Object.keys(systems).length) systems = await call("systems");
  reachable = true;
  if (!gentle || !typing()) draw();
  if (page === "overview") loadGraphs();
  document.getElementById("version").textContent = data.version;
}

/* Keeps the numbers current, without disturbing a page with forms on it */
async function tick() {
  if (!signedIn || polling || document.hidden) return;
  const before = reachable;
  try {
    live = await call("live");
    reachable = true;
  } catch {
    reachable = false;
  }
  if (!signedIn || polling) return;
  const [page] = where();
  if (LIVE.includes(page) || page === "devices" && !where()[1]) draw();
  if (page === "overview") loadGraphs();
  else if (page === "logs" && reachable) {
    more.logs = await call("log_entries", { hours: logView.hours }).catch(() => more.logs);
    if (where()[0] === "logs" && !window.getSelection().toString()) logsPage.fill?.();
  } else if (before !== reachable) drawTop(page);
}

async function begin() {
  await refresh();
  signedIn = true;
  if (!installed().length && !location.hash) location.hash = "setup";
  document.body.classList.remove("signed-out");
  startUp();
  watchJob();
}

async function leave() {
  try { await call("logout"); } catch { /* signed out either way */ }
  showLogin();
}
const crtKnob = document.getElementById("crt");
crtKnob.append(icon("devices"), el("span", {}, "CRT Mode"));
crtKnob.addEventListener("click", () => {
  localStorage.setItem("crt", localStorage.getItem("crt") === "1" ? "" : "1");
  applyLook();
  const box = document.getElementById("set-crt");
  if (box) box.checked = localStorage.getItem("crt") === "1";
});
const help = document.getElementById("help");
help.append(icon("info"), "Help");
const signOut = document.getElementById("sign-out");
signOut.append(icon("exit"), "Sign Out");
signOut.addEventListener("click", leave);

function closeJob() {
  jobBox.hidden = true;
  document.body.classList.remove("busy");
}
document.getElementById("job-close").addEventListener("click", closeJob);
window.addEventListener("hashchange", async () => {
  if (!signedIn) return;
  draw();
  if (where()[1] && ["services", "shares", "devices"].includes(where()[0]) && innerWidth < 1200) document.getElementById("panel")?.scrollIntoView();
  else if (location.hash === "#storage/drives") document.getElementById("drives-card").scrollIntoView();
  else if (location.hash === "#storage/nas") { const box = document.getElementById("nas-connect"); box.open = true; box.scrollIntoView(); }
  else window.scrollTo(0, 0);
  if (where()[0] === "overview") loadGraphs();
  if (!LIVE.includes(where()[0]) && !["files", "discs"].includes(where()[0]) && !typing()) try { await refresh(true); } catch { /* the next update tries again */ }
});
setInterval(tick, 5000);

applyLook();

const boot = document.getElementById("boot");
begin().then(() => boot.remove(), (error) => {
  if (main.querySelector(".login")) {
    boot.remove();
    document.getElementById("user").focus();
    return;
  }
  boot.firstElementChild.lastElementChild.remove();
  boot.firstElementChild.append(el("p", {}, error.message), el("button", { type: "button", onclick: () => location.reload() }, "Try Again"));
});
