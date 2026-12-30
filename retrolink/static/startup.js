"use strict";
/* The start-up screen: an old PC's memory count and checks, with what this server really has.
   It shows once in each browser tab, over a page that is already working, and any key or click skips it. */

const PACE = 2.1;       // larger is slower
const startUpOn = () => localStorage.getItem("startup") !== "off";

function startUp(asked = false) {
  if (!asked) {
    if (!startUpOn() || sessionStorage.getItem("started") || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  }
  sessionStorage.setItem("started", "1");
  const screen = el("div", { id: "startup", "aria-hidden": "true" }), lines = el("div", { class: "lines" });
  screen.append(el("div", { class: "head" }, el("img", { src: "/logo.svg", alt: "", width: 260, height: 41 })), lines, el("p", { class: "skip" }, "Press any key or tap to skip"));
  document.body.append(screen);

  let over = false;
  const finish = () => {
    if (over) return;
    over = true;
    window.removeEventListener("keydown", key, true);
    screen.classList.add("done");
    setTimeout(() => screen.remove(), 260);
  };
  const key = (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey || /^F\d/.test(event.key)) return;   // leave the browser's own keys alone
    event.preventDefault();
    event.stopPropagation();
    finish();
  };
  window.addEventListener("keydown", key, true);
  screen.addEventListener("click", finish);

  const wait = (time) => new Promise((done) => { setTimeout(done, over ? 0 : time * PACE); });
  const line = async (name, value = "", state = "", time = 90) => {
    if (over) return null;
    const shown = el("b", { class: state }, value), row = el("div", {}, value === "" ? name : el("span", {}, name), value === "" ? "" : shown);
    lines.append(row);
    screen.scrollTop = screen.scrollHeight;
    await wait(time);
    return shown;
  };
  /* A slow drive or NAS must not hold this up */
  const ask = (method) => Promise.race([call(method).catch(() => null), new Promise((done) => { setTimeout(done, 1500, null); })]);

  (async () => {
    const asked = [ask("system"), ask("storage")];
    await line(`RetroLink ${data.version}`, "", "", 160);
    const system = await asked[0];
    if (system) await line("Processor", `${system.cpu}, ${system.cores} ${system.cores === 1 ? "core" : "cores"}`);
    const total = Math.round(live.memory.total / 1024), memory = await line("Memory Test", "0K", "", 0);
    for (let step = 1; step <= 18 && !over; step++) {
      memory.textContent = `${Math.round(total * step / 18)}K${step === 18 ? " OK" : ""}`;
      await wait(38);
    }
    await line("Network", `${live.network.name || "None"}  ${data.ip}`);
    await line("\u00a0", "", "", 60);
    await line("Detecting drives...", "", "", 160);
    const found = await asked[1];
    for (const drive of found?.drives || []) await line(`  ${drive.model || drive.name}`, size(drive.size));
    for (const nas of data.nas) {
      const space = found?.connections.find((one) => one.kind === "nas" && one.name === nas.name)?.space;
      await line(`  ${nasName(nas.name).toUpperCase()}`, nas.connected ? space ? size(space.total) : "OK" : "NOT FOUND", nas.connected ? "" : "bad", 140);
    }
    await line("\u00a0", "", "", 60);
    await line("Checking services...", "", "", 160);
    for (const service of installed()) {
      const state = live.statuses[service.id];
      if (state !== "stopped") await line(`  ${service.title}`, state === "running" ? "OK" : "FAILED", state === "running" ? "good" : "bad", 75);
    }
    const online = live.devices.filter((device) => device.online).length;
    await line("\u00a0", "", "", 60);
    await line("Devices online", String(online));
    await line("Ready.", "", "ready", 750);
    finish();
  })().catch(finish);
}
