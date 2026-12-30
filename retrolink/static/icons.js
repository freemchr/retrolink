"use strict";

/* Line icons, drawn for RetroLink on a 24 by 24 grid. */
const LINES = {
  overview: "M4 11l8-7 8 7v9h-5v-6h-6v6H4z",
  services: "M12 3l9 5-9 5-9-5zM3 12l9 5 9-5M3 16l9 5 9-5",
  devices: "M3 4h18v12H3zM9 20h6M12 16v4",
  shares: "M3 6h6l2 2h10v11H3z",
  storage: "M4 6c0-4 16-4 16 0v12c0 4-16 4-16 0zM4 6c0 4 16 4 16 0M4 12c0 4 16 4 16 0",
  setup: "M4 20L15 9M13 7l4 4M18 3v4M16 5h4M7 4v3M5.500 5.500h3M19 14v3M17.500 15.500h3",
  files: "M6 3h8l4 4v14H6zM14 3v4h4M12 18v-6M9.500 14L12 11.500 14.500 14",
  discs: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 14.500a2.500 2.500 0 100-5 2.500 2.500 0 000 5zM6.500 12A5.500 5.500 0 0112 6.500",
  router: "M3 13h18v7H3zM7 13V4M17 13V4M6.500 16.500h.01M9.500 16.500h.01M14 16.500h4",
  network: "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4",
  logs: "M5 3h14v18H5zM8 8h8M8 12h8M8 16h5",
  settings: "M12 9a3 3 0 100 6 3 3 0 000-6zM10 3h4l.6 2.6 2 1.1 2.5-.8 2 3.500-2 1.800v2.200l2 1.800-2 3.500-2.500-.800-2 1.100L14 21.600h-4l-.600-2.600-2-1.100-2.500.800-2-3.500 2-1.800v-2.200l-2-1.800 2-3.500 2.500.800 2-1.100z",
  clients: "M9 11a3.500 3.500 0 100-7 3.500 3.500 0 000 7zM2 20c0-8 14-8 14 0M16 4.500a3.500 3.500 0 010 6M18 14c3 .800 4 3 4 6",
  clock: "M12 3a9 9 0 100 18 9 9 0 000-18zM12 7v5l4 2",
  traffic: "M8 20V5M4 9l4-4 4 4M16 4v15M12 15l4 4 4-4",
  health: "M2 12h5l3-7 4 14 3-7h5",
  cpu: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4",
  memory: "M2 7h20v9H2zM6 10v3M10 10v3M14 10v3M18 10v3M5 16v3M19 16v3",
  temperature: "M10 4a2 2 0 014 0v9a4.500 4.500 0 11-4 0zM12 9v8",
  search: "M10.500 4a6.500 6.500 0 100 13 6.500 6.500 0 000-13zM15.500 15.500L21 21",
  plus: "M12 4v16M4 12h16",
  restart: "M20 5v5h-5M20 10a8 8 0 10.500 5",
  warning: "M12 3l10 18H2zM12 10v5M12 17.500v.500",
  terminal: "M2 4h20v16H2zM6 9l3 3-3 3M12 15h5",
  exit: "M14 4H5v16h9M10 12h11M17 8l4 4-4 4",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5",
  eye: "M2 12c5-8 15-8 20 0-5 8-15 8-20 0zM12 9a3 3 0 100 6 3 3 0 000-6z",
  info: "M12 3a9 9 0 100 18 9 9 0 000-18zM12 11v6M12 7v.500",
  cross: "M12 3a9 9 0 100 18 9 9 0 000-18zM9 9l6 6M15 9l-6 6",
  play: "M7 4l12 8-12 8z",
  power: "M12 3v9M7 6a8 8 0 1010 0",
  lock: "M5 11h14v10H5zM8 11V7c0-5 8-5 8 0v4M12 15v2",
  shield: "M12 3l8 3c0 8-3 13-8 15-5-2-8-7-8-15z",
  swap: "M3 9h17l-4-4M21 15H4l4 4",
  drive: "M5 5h14l2 9v5H3v-5zM3 14h18M17 16.500h1",
  copy: "M8 8h12v13H8zM16 8V3H4v13h4",
  check: "M4 12l5 6L20 6",
  up: "M12 20V4M6 10l6-6 6 6",
  down: "M12 4v16M6 14l6 6 6-6",
};

/* Small colour pictures: [colour, path] pairs on a 48 by 32 grid. */
const BEIGE = "#d8cfb4", SHADE = "#a89f84", DARK = "#2b3440", SCREEN = "#0f1a24";
const wedge = (...extra) => [[SHADE, "M3 24h42v4H3z"], [BEIGE, "M6 11h36l3 13H3z"], ["#f3edda", "M9 14h24v2H9zM8 17h26v2H8zM8 20h26v2H8zM36 14h4v2h-4zM36 17h5v2h-5zM36 20h6v2h-6z"], ...extra];
const box = (...extra) => [[DARK, "M4 10h40v14H4z"], ["#465362", "M4 10h40v3H4z"], ["#19212b", "M6 24h6v2H6zM36 24h6v2h-6z"], ...extra];
const PICTURES = {
  mac: [[BEIGE, "M14 2h20v28H14z"], [SHADE, "M14 27h20v3H14z"], [SCREEN, "M17 5h14v11H17z"], ["#8fd3ff", "M21 8h2v3h-2zM25 8h2v3h-2zM20 13h8v1h-8z"], [DARK, "M24 20h7v1h-7z"]],
  dos: [[BEIGE, "M4 3h24v18H4zM11 21h10v4H11zM7 25h18v3H7z"], [SCREEN, "M7 6h18v12H7z"], ["#4dff7c", "M9 9h2v1H9zM11 10h2v1h-2zM9 11h2v1H9zM14 12h4v1h-4z"], [BEIGE, "M32 3h12v25H32z"], [DARK, "M34 6h8v1h-8zM34 9h8v1h-8z"], [SHADE, "M34 14h8v11h-8z"]],
  windows: [[BEIGE, "M4 3h24v18H4zM11 21h10v4H11zM7 25h18v3H7z"], ["#1b7f8c", "M7 6h18v12H7z"], ["#c9d1d9", "M10 8h9v6h-9zM7 16h18v2H7z"], ["#2447a8", "M10 8h9v2h-9z"], [BEIGE, "M32 3h12v25H32z"], [DARK, "M34 6h8v1h-8zM34 9h8v1h-8z"]],
  amiga: wedge(["#e0483b", "M36 12h4v1h-4z"]),
  atari: wedge(["#7d8793", "M9 11h30v2H9z"]),
  commodore: wedge(["#e0483b", "M38 12h1v1h-1z"], ["#f0a030", "M39 12h1v1h-1z"], ["#4d9dff", "M40 12h1v1h-1z"]),
  mister: box(["#19d3c5", "M9 17h2v2H9zM13 17h2v2h-2zM17 17h2v2h-2z"], ["#ffc83d", "M36 17h3v2h-3z"]),
  playstation: box(["#4d8dff", "M8 16h10v1H8zM8 19h16v1H8z"], ["#19212b", "M28 15h13v6H28z"]),
  xbox: box(["#58d957", "M22 15h5v5h-5z"], ["#19212b", "M7 16h12v2H7zM30 16h11v2H30z"]),
  handheld: [[BEIGE, "M15 1h18v30H15z"], ["#7f8f3a", "M18 4h12v10H18z"], [DARK, "M19 20h6v2h-6zM21 18h2v6h-2z"], ["#a03060", "M28 18h3v3h-3zM26 21h3v3h-3z"]],
  modern: [["#7d8793", "M8 5h32v19H8zM3 25h42v3H3z"], [SCREEN, "M10 7h28v15H10z"], ["#19d3c5", "M14 11h10v1H14zM14 14h16v1H14z"]],
  other: [["#465362", "M8 8h32v17H8z"], ["#19d3c5", "M12 19h3v2h-3zM17 19h3v2h-3zM22 19h3v2h-3z"], ["#2b3440", "M12 11h24v4H12z"]],
};

function svg(tag, attributes, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

const icon = (name) => svg("svg", { class: "icon", viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: LINES[name] }));

const PHOTOS = { mister: "mister", amiga: "amiga", atari: "atari", commodore: "commodore", spectrum: "spectrum", playstation: "playstation", dos: "dos", mac: "mac", xbox: "xbox", handheld: "handheld", windows: "modern", modern: "modern" };

/* The pixel drawing for each kind of device. Other names are drawings themselves */
const DRAWN = { windows: "oldwindows", playstation: "ps2" };
const pixelArt = () => localStorage.getItem("pictures") !== "photos";

function pixels(name) {
  return svg("svg", { class: "picture pixels", viewBox: PIXELS.size, "shape-rendering": "crispEdges", "aria-hidden": "true" },
    ...PIXELS.paths(name).map(([fill, light, d]) => svg("path", light ? { fill, d, class: "lit" } : { fill, d })));
}

/* A device as pixel art, or as a photo for those who prefer that. "drawn" names a more exact drawing than its kind */
function picture(kind, drawn = DRAWN[kind] || kind) {
  if (pixelArt()) return pixels(PIXELS.names.includes(drawn) ? drawn : "other");
  if (!PHOTOS[kind]) return drawing(kind);
  const node = document.createElement("img");
  node.src = `/img/${PHOTOS[kind]}.webp`;
  node.alt = "";
  node.className = "picture";
  return node;
}

/* Storage: nas, ssd or hdd */
function photo(name) {
  if (pixelArt()) return pixels(name);
  const node = document.createElement("img");
  node.src = `/img/${name}.webp`;
  node.alt = "";
  return node;
}

const drawing = (kind) => svg("svg", { class: "picture", viewBox: "0 0 48 32", "aria-hidden": "true" },
  ...(PICTURES[kind] || PICTURES.other).map(([fill, d]) => svg("path", { fill, d })));

/* Badges that stand for a service */
const BADGES = { dialup: ["56K", "#ff9d5c"], bbs: ["BBS", "#58d957"], syncthing: ["SYNC", "#58d957"], wrp: ["WWW", "#19d3c5"], chat: ["AIM", "#ffc83d"], netdrive: ["DOS", "#7fd0ff"], adtpro: ["A2", "#58d957"], oldweb: ["WWW", "#7fd0ff"], clock: ["TIME", "#ffc83d"], gopher: ["GO", "#58d957"], nfs: ["NFS", "#e8eef4"], tftp: ["TFTP", "#c69bff"], tnfs: ["8BIT", "#ff9d5c"], webfiles: ["WEB", "#7fd0ff"], etherdfs: ["DOS", "#e8eef4"], udpfs: ["PS2", "#4d8dff"], ps3netsrv: ["PS3", "#ffc83d"], netiso: ["360", "#58d957"], ftp: ["FTP", "#c69bff"], samba: ["SMB", "#19d3c5"] };
function serviceIcon(id) {
  if (!BADGES[id]) return picture("mac");
  const [text, colour] = BADGES[id];
  return svg("svg", { class: "picture", viewBox: "0 0 48 32", "aria-hidden": "true" },
    svg("rect", { x: 5, y: 4, width: 38, height: 24, rx: 3, fill: "none", stroke: colour, "stroke-width": 2 }),
    svg("text", { x: 24, y: 21, "text-anchor": "middle", fill: colour, "font-size": text.length > 3 ? 11 : 13, "font-weight": 700 }, text));
}
