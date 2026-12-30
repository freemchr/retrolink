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
  const control = button(layout.enabled ? "Turn off" : "Turn on", toggle, layout.enabled ? "quiet" : "");
  control.setAttribute("aria-label", `${control.textContent} ${layout.name}`);
  return el("div", { class: "row" },
    el("div", {}, el("h3", {}, layout.name), el("p", { class: "soft" }, layout.summary),
      layout.enabled && layout.note ? el("p", { class: "warn" }, layout.note) : ""),
    layout.enabled && layout.used_by.length ? el("span", { class: "soft" }, `On for ${layout.used_by.join(", ")}`) : control);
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
