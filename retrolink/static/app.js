"use strict";

const main = document.getElementById("main");
const signOut = document.getElementById("sign-out");
const jobBox = document.getElementById("job");
let polling = false;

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
    else if (key === "for") node.htmlFor = value;
    else if (key.startsWith("aria-")) node.setAttribute(key, value);
    else node[key] = value;
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== ""));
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
    if (signOut.hidden) return;
    showJob({ title: "That didn't work", status: "failed", error: error.message, log: "" });
  } finally {
    control.disabled = false;
  }
}

const gigabytes = (bytes) => `${Math.round(bytes / 1e9)} GB`;

/* -- sign in ---------------------------------------------------------------- */

function showLogin() {
  signOut.hidden = true;
  jobBox.hidden = true;
  document.body.classList.remove("busy");
  const password = el("input", { type: "password", id: "password", autocomplete: "current-password", required: true });
  const error = el("p", { class: "error" });
  error.setAttribute("role", "alert");
  const form = el("form", {
    onsubmit: async (event) => {
      event.preventDefault();
      error.textContent = "";
      try {
        await call("login", { password: password.value });
        await refresh();
        watchJob();
      } catch (problem) {
        error.textContent = problem.message;
        password.select();
      }
    },
  }, el("h2", {}, "Sign in"), el("div", {}, el("label", { for: "password" }, "Web password"), password), error, el("button", {}, "Sign in"));
  main.replaceChildren(el("div", { class: "login panel" }, form));
  password.focus();
}

/* -- dashboard -------------------------------------------------------------- */

async function refresh() {
  const data = await call("overview");
  const systems = data.nas.length ? await call("systems") : {};
  signOut.hidden = false;
  const open = new Set([...main.querySelectorAll("details[open]")].map((node) => node.id));
  const groups = [...new Set(data.services.map((service) => service.group))];
  main.replaceChildren(
    storage(data),
    data.share_password_set ? "" : el("p", { class: "warn" }, "Set the share password below before you connect your devices."),
    ...groups.flatMap((group) => [
      el("h2", {}, group),
      el("div", { class: "panel" }, data.services.filter((service) => service.group === group).map(serviceRow)),
    ]),
    el("h2", {}, "Games on another NAS"),
    el("p", { class: "soft" }, "Use the games you already keep on a Synology or other NAS, without copying them."),
    el("div", { class: "panel" }, data.nas.map((nas) => nasRow(nas, systems)), nasConnect(data)),
    el("h2", {}, "Folder layouts"),
    el("p", { class: "soft" }, `Keep one copy of each game in ${data.storage}/roms. A layout shows it under the folder names a device expects.`),
    el("div", { class: "panel" }, data.layouts.map(layoutRow)),
    el("h2", {}, "Passwords"),
    el("div", { class: "panel" }, sharePassword(data), webPassword()),
  );
  for (const node of main.querySelectorAll("details")) node.open = open.has(node.id);
}

function storage(data) {
  const disk = data.disk;
  return el("div", { class: "panel" }, el("div", {},
    el("h3", {}, `${data.hostname} at ${data.ip}`),
    el("p", { class: "soft" }, disk ? `${data.storage}: ${gigabytes(disk.free)} free of ${gigabytes(disk.total)}` : `${data.storage} is missing. Is the drive plugged in?`),
    disk ? el("meter", { max: disk.total, high: disk.total * 0.9, value: disk.used, "aria-label": "Storage used" }) : ""));
}

function serviceRow(service) {
  const run = (method, params) => () => startJob(method, { service: service.id, ...params });
  const running = service.status === "running";
  const form = settingsForm(service);
  const remove = () => {
    if (!confirm(`Remove ${service.name}? Your games and saves are kept.`)) return;
    return startJob("remove", { service: service.id });
  };
  const disk = service.id === "etherdfs" && service.installed ? dosDisk() : "";
  const log = el("pre", { hidden: true, tabIndex: 0 });
  const showLog = async () => {
    log.textContent = (await call("logs", { service: service.id })) || "The log is empty.";
    log.hidden = false;
  };
  return el("div", {},
    el("div", { class: "row" },
      el("div", {}, el("h3", {}, service.name), el("p", { class: "soft" }, service.summary)),
      el("span", { class: `status ${service.status.replace(" ", "-")}` }, service.status[0].toUpperCase() + service.status.slice(1))),
    service.installed && service.help ? el("p", {}, service.help) : "",
    disk,
    el("details", { id: `service-${service.id}` },
      el("summary", {}, service.installed ? "Manage" : "Set up"),
      el("div", {},
        service.insecure ? el("p", { class: "warn" }, service.insecure) : "",
        el("p", { class: "soft" }, `Network ports: ${service.ports.join(", ")}`),
        form,
        service.installed ? el("div", { class: "buttons" },
          running ? button("Restart", run("control", { action: "restart" }), "quiet") : button("Start", run("control", { action: "start" })),
          running ? button("Stop", run("control", { action: "stop" }), "quiet") : "",
          button("Show log", showLog, "quiet"),
          button("Remove", remove, "danger")) : "",
        log)));
}

function settingsForm(service) {
  const fields = service.settings.map((setting) => {
    const id = `${service.id}-${setting.key}`;
    if (setting.type === "bool") {
      const input = el("input", { type: "checkbox", id, checked: setting.value === true });
      return { key: setting.key, read: () => input.checked, node: el("div", {},
        el("label", { class: "check", for: id }, input, setting.label), el("p", { class: "soft" }, setting.help)) };
    }
    const input = setting.type === "text"
      ? el("input", { type: "text", id, value: setting.value, required: true })
      : el("select", { id }, setting.choices.map((choice) => el("option", { selected: choice === setting.value }, choice)));
    return { key: setting.key, read: () => input.value.trim(), node: el("div", {},
      el("label", { for: id }, setting.label), input, el("p", { class: "soft" }, setting.help)) };
  });
  if (service.installed && !fields.length) return "";
  const submit = el("button", {}, service.installed ? "Save settings" : "Install");
  return el("form", {
    onsubmit: (event) => {
      event.preventDefault();
      const settings = Object.fromEntries(fields.map((field) => [field.key, field.read()]));
      attempt(submit, () => startJob("install", { service: service.id, settings }));
    },
  }, ...fields.map((field) => field.node), submit);
}

function layoutRow(layout) {
  const toggle = () => startJob("layout", { layout: layout.id, enabled: !layout.enabled });
  const control = button(layout.enabled ? "Turn off" : "Turn on", toggle, "quiet");
  control.setAttribute("aria-label", `${control.textContent} ${layout.name}`);
  return el("div", { class: "row" },
    el("div", {}, el("h3", {}, layout.name), el("p", { class: "soft" }, layout.summary),
      layout.enabled && layout.note ? el("p", { class: "warn" }, layout.note) : ""),
    layout.enabled && layout.used_by.length ? el("span", { class: "soft" }, `On for ${layout.used_by.join(", ")}`) : control);
}

/* A labelled text box or list. Choices are [value, text] pairs. */
function field(id, label, options = {}, choices = null) {
  const input = choices
    ? el("select", { id }, choices.map(([value, text]) => el("option", { value }, text)))
    : el("input", { type: "text", id, required: true, ...options });
  return { input, node: el("div", {}, el("label", { for: id }, label), input) };
}

/* -- DOS setup disk --------------------------------------------------------- */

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
    box.replaceChildren(el("form", { onsubmit: (event) => event.preventDefault() }, card.node, isa, drive.node, size.node, button("Download disk image", save),
      el("p", { class: "soft" }, "Write it to a floppy, or use it in a floppy emulator such as a Gotek. On the DOS PC, type A: and then CONNECT. Type INSTALL to keep it on the hard disk.")));
  };
  return el("details", { id: "dos-disk", ontoggle: (event) => { if (event.target.open && !box.firstChild) attempt(event.target, fill); } },
    el("summary", {}, "Make a setup disk for a DOS PC"), box);
}

/* -- another NAS ------------------------------------------------------------ */

function nasRow(nas, systems) {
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
  const remove = () => {
    if (confirm(`Disconnect ${nas.name}? Nothing on it is changed.`)) return startJob("nas_remove", { name: nas.name });
  };
  return el("div", {},
    el("div", { class: "row" },
      el("div", {}, el("h3", {}, nas.name), el("p", { class: "soft" }, `${nas.share} on ${nas.host}, ${nas.writable ? "devices can change files" : "read-only"}`)),
      el("span", { class: `status ${nas.connected ? "running" : "stopped"}` }, nas.connected ? "Connected" : "Connects when used")),
    el("p", {}, used.length ? `Using ${used.length} of ${nas.folders.length} folders. On your devices, open a system's folder and look for '${nas.name}'.` : "No games folders recognised yet. Choose what each folder holds below."),
    el("details", { id: `nas-${nas.name}` }, el("summary", {}, "Choose folders"), el("div", {},
      nas.folders.map(folderRow),
      el("div", { class: "buttons" }, button("Look for new folders", () => startJob("nas_refresh", { name: nas.name }), "quiet"), button("Disconnect", remove, "danger")))));
}

function nasConnect(data) {
  const host = field("nas-host", "NAS address", { placeholder: "192.168.1.20" });
  const user = field("nas-user", "User name on the NAS", { autocomplete: "off" });
  const password = field("nas-password", "Password on the NAS", { type: "password", autocomplete: "off" });
  const found = el("div", { class: "buttons" });
  const second = el("div", {});
  const taken = new Set(data.nas.map((nas) => nas.name));
  let name = "synology";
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
  const next = el("button", {}, "Show shared folders");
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
        if (job.status === "done") { jobBox.hidden = true; document.body.classList.remove("busy"); chooseShare(job.result); }
      });
    },
  }, el("div", {}, button("Find it for me", search, "quiet"), found), host.node, user.node, password.node,
  el("p", { class: "soft" }, "Tip: make a user on the NAS just for RetroLink, with read-only access to your games."), next);
  return el("details", { id: "nas-connect", class: "wide" }, el("summary", {}, "Connect a NAS"), el("div", {}, form, second));
}

/* -- passwords -------------------------------------------------------------- */

function passwordForm(title, text, fields, method, done) {
  const inputs = fields.map(([key, label, autocomplete]) => {
    const input = el("input", { type: "password", id: `${method}-${key}`, autocomplete, required: true });
    return { key, input, node: el("div", {}, el("label", { for: input.id }, label), input) };
  });
  const message = el("p", {});
  message.setAttribute("role", "status");
  const submit = el("button", {}, "Change password");
  return el("details", { id: method }, el("summary", {}, title), el("div", {}, el("form", {
    onsubmit: async (event) => {
      event.preventDefault();
      const values = Object.fromEntries(inputs.map(({ key, input }) => [key, input.value]));
      message.className = "error";
      message.textContent = "";
      if (values.password !== values.again) {
        message.textContent = "The two new passwords don't match.";
        return;
      }
      delete values.again;
      submit.disabled = true;
      try {
        await call(method, values);
        message.className = "";
        message.textContent = "Password changed.";
        await done();
      } catch (error) {
        message.textContent = error.message;
      } finally {
        submit.disabled = false;
      }
    },
  }, el("p", { class: "soft" }, text), ...inputs.map(({ node }) => node), message, submit)));
}

const sharePassword = (data) => passwordForm("Share password",
  `Your devices sign in as '${data.user}' with this. Old devices send it unprotected, so don't reuse a password you care about.`,
  [["password", "New share password", "new-password"], ["again", "Type it again", "new-password"]], "share_password", refresh);

const webPassword = () => passwordForm("Web password", "Used to sign in to this page. Changing it signs everyone out.",
  [["current", "Current web password", "current-password"], ["password", "New web password", "new-password"], ["again", "Type it again", "new-password"]],
  "web_password", async () => showLogin());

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
  } catch (error) {
    if (!signOut.hidden) showJob({ title: "Lost contact with RetroLink", status: "failed", error: error.message, log: "" });
  } finally {
    polling = false;
  }
}

document.getElementById("job-close").addEventListener("click", () => {
  jobBox.hidden = true;
  document.body.classList.remove("busy");
});
signOut.addEventListener("click", async () => {
  try { await call("logout"); } catch { /* signed out either way */ }
  showLogin();
});

refresh().then(watchJob).catch((error) => {
  if (signOut.hidden && main.querySelector(".login")) return;
  main.replaceChildren(el("p", { class: "error" }, error.message));
});
