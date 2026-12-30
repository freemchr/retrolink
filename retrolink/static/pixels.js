"use strict";
/* Pixel art of the machines, drawn on a grid of 40 by 30 and shown as SVG. Drawn for RetroLink */

const PIXELS = (() => {
  const W = 40, H = 30;
  /* Body colours: outline, light, middle, shadow */
  const BEIGE = ["#6f6650", "#f0e6cc", "#d9cda9", "#b3a57f"], GREY = ["#4a4f57", "#d5dae0", "#aeb5bd", "#848c96"], DARK = ["#5a6472", "#59626e", "#363d47", "#22272f"];
  const BLACK = ["#4d5663", "#3c4450", "#232932", "#171b22"], WHITE = ["#7d8792", "#ffffff", "#e3e8ec", "#b9c1c9"], PURPLE = ["#292050", "#9a8bdc", "#6a5ab5", "#483b8a"], BROWN = ["#4d3d2b", "#c9b08a", "#a58b66", "#7c6547"];
  const GLASS = "#101820", INK = "#0d1015", TEAL = "#19d3c5", GREEN = "#4be36a", AMBER = "#ffbf3f", RED = "#ff5a50";

  function canvas() {
    const grid = Array.from({ length: H }, () => Array(W).fill(""));
    const at = (x, y, w, h, colour) => { for (let j = Math.max(0, y); j < Math.min(H, y + h); j++) for (let i = Math.max(0, x); i < Math.min(W, x + w); i++) grid[j][i] = colour; };
    /* A block with an outline, soft corners, light from the top left */
    const box = (x, y, w, h, [line, light, middle, shadow]) => {
      at(x + 1, y, w - 2, h, line); at(x, y + 1, w, h - 2, line);
      at(x + 1, y + 1, w - 2, h - 2, middle); at(x + 1, y + 1, w - 2, 1, light); at(x + 1, y + 1, 1, h - 2, light);
      at(x + 1, y + h - 2, w - 2, 1, shadow); at(x + w - 2, y + 1, 1, h - 2, shadow);
    };
    /* Rows of pixels from text, with a letter for each colour. "*" before a colour means it is light from a screen or lamp */
    const art = (x, y, rows, colours) => rows.forEach((row, j) => [...row].forEach((letter, i) => { if (letter !== " " && letter !== ".") at(x + i, y + j, 1, 1, colours[letter]); }));
    const keys = (x, y, columns, rows, colour, gap = 2) => { for (let j = 0; j < rows; j++) for (let i = 0; i < columns; i++) at(x + i * gap, y + j * 2, 1, 1, colour); };
    const screen = (x, y, w, h, colour) => { at(x, y, w, h, GLASS); at(x + 1, y + 1, w - 2, h - 2, `*${colour}`); };
    return { grid, at, box, art, keys, screen };
  }

  const MACHINES = {
    mac({ at, box, screen }) {
      box(9, 1, 22, 26, BEIGE); at(10, 27, 20, 2, BEIGE[0]); at(11, 27, 18, 1, BEIGE[3]);
      screen(12, 4, 16, 13, "#dfe8ea");
      at(13, 5, 14, 1, "*#ffffff"); at(14, 5, 3, 1, "*#5b6670");
      at(14, 8, 9, 7, "*#5b6670"); at(15, 9, 7, 5, "*#ffffff"); at(16, 10, 5, 1, "*#2a3138"); at(16, 12, 3, 1, "*#2a3138"); at(24, 8, 2, 2, "*#5b6670"); at(24, 12, 2, 2, "*#5b6670");
      at(20, 21, 8, 1, BEIGE[0]); at(12, 21, 2, 2, TEAL);
    },
    dos({ at, box, art, keys, screen }) {
      box(9, 1, 21, 15, BEIGE); screen(11, 3, 15, 11, "#0c2415");
      art(13, 5, ["##.##..#", "#.#.#.#.", "##.##.#."], { "#": `*${GREEN}` }); at(13, 10, 5, 1, `*${GREEN}`); at(19, 10, 2, 1, "*#b6ffc6"); at(27, 11, 1, 2, BEIGE[0]);
      box(4, 16, 31, 8, BEIGE); at(20, 18, 12, 2, BEIGE[0]); at(21, 18, 10, 1, "#3a3527"); at(20, 21, 12, 1, BEIGE[0]); at(6, 18, 4, 1, BEIGE[3]); at(6, 20, 4, 1, BEIGE[3]); at(12, 21, 1, 1, `*${RED}`);
      box(2, 25, 34, 5, BEIGE); keys(5, 26, 14, 1, BEIGE[0]); keys(4, 28, 15, 1, BEIGE[3]);
    },
    oldwindows({ at, box, keys, screen }) {
      box(2, 2, 24, 19, BEIGE); screen(4, 4, 20, 14, "#008080");
      at(5, 16, 18, 1, "*#c3c7cb"); at(5, 16, 3, 1, "*#ffffff"); at(6, 6, 2, 2, "*#ffe98a"); at(6, 10, 2, 2, "*#ffffff");
      at(11, 6, 10, 8, "*#c3c7cb"); at(11, 6, 10, 2, "*#10218b"); at(20, 6, 1, 1, "*#ffffff"); at(12, 9, 8, 4, "*#ffffff");
      at(10, 21, 8, 2, BEIGE[3]); at(7, 22, 14, 1, BEIGE[0]);
      box(28, 1, 10, 23, BEIGE); at(30, 4, 6, 2, BEIGE[0]); at(30, 7, 6, 1, BEIGE[3]); at(30, 9, 6, 1, BEIGE[0]); at(32, 14, 2, 2, BEIGE[0]); at(30, 18, 1, 1, `*${GREEN}`); at(32, 18, 1, 1, `*${AMBER}`);
      box(2, 25, 27, 5, BEIGE); keys(4, 26, 12, 1, BEIGE[0]); keys(4, 28, 12, 1, BEIGE[3]); box(32, 25, 5, 5, BEIGE);
    },
    modern({ at, box, keys, screen }) {
      box(6, 2, 28, 18, DARK); screen(8, 4, 24, 14, "#1c6fd1");
      at(9, 5, 22, 5, "*#2f8df0"); at(10, 6, 2, 2, "*#cfe9ff"); at(10, 10, 2, 2, "*#ffd873"); at(15, 7, 13, 8, "*#f7fafb"); at(15, 7, 13, 1, "*#8fa3b8"); at(17, 9, 7, 1, "*#8fa3b8"); at(17, 11, 9, 1, "*#8fa3b8"); at(17, 13, 5, 1, "*#19d3c5"); at(9, 16, 22, 1, "*#0c3a72");
      at(5, 20, 30, 1, INK); box(3, 21, 34, 6, DARK); keys(6, 22, 14, 1, "#8a94a1"); keys(6, 24, 14, 1, "#6a7481"); at(16, 25, 8, 1, INK);
    },
    amiga({ at, box, keys, screen }) {
      box(9, 1, 22, 17, BEIGE); screen(11, 3, 18, 12, "#1b56b8"); at(12, 4, 16, 1, "*#ffffff");
      at(14, 7, 6, 6, "*#ffffff"); at(15, 8, 4, 4, "*#ff8a1e"); at(22, 7, 4, 3, "*#ff8a1e"); at(22, 11, 4, 1, "*#ffffff"); at(27, 16, 2, 1, `*${GREEN}`);
      at(14, 18, 12, 1, BEIGE[3]);
      box(1, 19, 38, 10, BEIGE); keys(4, 21, 12, 3, BEIGE[0]); at(8, 27, 12, 1, "#fffaf0"); at(30, 21, 6, 1, BEIGE[3]); at(30, 23, 6, 1, BEIGE[3]); at(30, 25, 6, 1, BEIGE[3]); at(33, 27, 2, 1, `*${RED}`); at(36, 27, 1, 1, `*${GREEN}`);
    },
    atari({ at, box, keys, screen }) {
      box(9, 1, 22, 16, GREY); screen(11, 3, 18, 11, "#46d15a"); at(12, 4, 16, 1, "*#ffffff"); at(13, 6, 3, 2, "*#ffffff"); at(13, 9, 3, 2, "*#ffffff"); at(19, 6, 8, 6, "*#ffffff"); at(19, 6, 8, 1, "*#222b33"); at(20, 8, 5, 1, "*#222b33");
      at(14, 17, 12, 1, GREY[3]);
      box(1, 18, 38, 11, GREY); for (let x = 5; x < 35; x += 3) { at(x + 1, 19, 2, 1, GREY[0]); at(x, 20, 2, 1, GREY[0]); }
      keys(4, 22, 12, 3, WHITE[1]); at(9, 27, 11, 1, WHITE[1]); at(30, 22, 6, 5, GREY[3]); keys(31, 22, 3, 3, GREY[0]);
    },
    sidecart({ at, box, art }) {
      box(9, 2, 22, 22, DARK); at(11, 4, 18, 13, "#e8edf1"); at(11, 4, 18, 3, TEAL); art(14, 9, [".####.####.", "#......#...", ".###...#...", "....#..#...", "####...#..."], { "#": "#2a3138" });
      at(12, 19, 16, 1, INK); at(12, 21, 16, 1, INK); at(27, 15, 1, 1, `*${GREEN}`);
      at(12, 24, 16, 4, "#1e6b3c"); at(12, 24, 16, 1, "#2f9a58"); for (let x = 13; x < 27; x += 2) at(x, 26, 1, 2, "#ffd873");
      art(32, 4, ["####.", "....#", "##..#", "..#.#", "#.#.#"], { "#": `*${TEAL}` });
    },
    commodore({ at, box, keys, screen }) {
      box(8, 1, 24, 16, BROWN); screen(10, 3, 20, 11, "#7b71d8"); at(12, 5, 16, 7, "*#40349c"); at(13, 6, 9, 1, "*#a9a1f5"); at(13, 8, 5, 1, "*#a9a1f5"); at(13, 10, 1, 1, "*#a9a1f5");
      box(1, 18, 38, 11, BROWN); keys(4, 21, 13, 3, "#33271a"); at(9, 27, 15, 1, "#33271a"); at(33, 20, 3, 1, "#33271a"); at(33, 22, 3, 1, "#33271a"); at(33, 24, 3, 1, "#33271a"); at(31, 19, 1, 1, `*${RED}`); at(4, 19, 5, 1, "#ece4d6");
    },
    spectrum({ at, box, keys }) {
      box(1, 7, 38, 19, BLACK); at(3, 9, 7, 1, "#cfd6dd"); keys(4, 13, 16, 1, "#aeb8c2"); keys(5, 15, 15, 1, "#aeb8c2"); keys(4, 17, 16, 1, "#aeb8c2"); keys(5, 19, 13, 1, "#aeb8c2"); at(4, 22, 20, 1, "#aeb8c2");
      ["#ff3b30", "#ffd60a", "#34c759", "#0a9bff"].forEach((colour, i) => { for (let j = 0; j < 8; j++) at(23 + i * 2 + (7 - j), 17 + j, 2, 1, colour); });
    },
    mister({ at, box, art }) {
      box(3, 8, 34, 18, BLACK); at(5, 10, 30, 2, BLACK[3]); for (let x = 6; x < 34; x += 3) at(x, 10, 2, 1, BLACK[0]);
      art(7, 14, ["###.###.###.###", "#...#.#.#...#.#", "##..###.#.#.###", "#...#...#.#.#.#", "#...#...###.#.#"], { "#": "#dfe6ec" });
      at(24, 14, 9, 7, "#12171d"); at(25, 15, 7, 5, `*${TEAL}`); at(26, 16, 3, 1, "*#07332f"); at(26, 18, 5, 1, "*#07332f");
      at(6, 22, 5, 2, "#aab3bc"); at(12, 22, 5, 2, "#aab3bc"); at(19, 22, 1, 1, `*${GREEN}`); at(21, 22, 1, 1, `*${AMBER}`); at(23, 22, 1, 1, `*${RED}`); at(6, 26, 4, 1, BLACK[0]); at(30, 26, 4, 1, BLACK[0]);
    },
    xbox({ at, box, art }) {
      box(1, 7, 38, 18, DARK); at(3, 9, 34, 1, DARK[1]);
      art(3, 9, ["##............................####".slice(0, 34), ".###........................###...".slice(0, 34), "...###....................###.....".slice(0, 34)], { "#": INK });
      at(14, 10, 12, 10, INK); at(13, 12, 14, 6, INK); at(15, 11, 10, 8, "*#1c7a1f"); at(14, 13, 12, 4, "*#1c7a1f"); at(16, 12, 8, 5, "*#3fae35"); at(17, 12, 4, 2, "*#a6ff6b");
      at(3, 21, 9, 1, INK); at(28, 21, 3, 2, INK); at(33, 21, 3, 2, INK); at(4, 25, 5, 2, INK); at(31, 25, 5, 2, INK);
    },
    xbox360({ at, box, art }) {
      box(11, 0, 18, 29, WHITE); at(12, 10, 2, 9, WHITE[3]); at(26, 10, 2, 9, WHITE[3]); at(15, 3, 10, 1, WHITE[3]); at(15, 5, 10, 1, "#8b96a1");
      at(16, 16, 8, 8, WHITE[0]); at(17, 17, 6, 6, "#f7fafb"); art(17, 17, ["####..", "#.....", "#.....", "......", "......", "......"], { "#": `*${GREEN}` }); at(19, 19, 2, 2, "#8b96a1"); at(16, 10, 8, 1, WHITE[3]); at(9, 28, 22, 2, WHITE[0]); at(10, 28, 20, 1, WHITE[3]);
    },
    ps2({ at, box, art }) {
      box(2, 6, 36, 9, BLACK); box(4, 15, 32, 9, BLACK); for (let x = 5; x < 34; x += 2) { at(x, 8, 1, 2, BLACK[3]); }
      at(15, 11, 20, 1, "#0c0f13"); at(5, 12, 7, 1, "*#3e7bff"); at(6, 18, 5, 4, "#0c0f13"); at(13, 18, 5, 4, "#0c0f13"); at(28, 17, 2, 2, `*${RED}`); at(32, 17, 2, 2, "*#3e7bff"); at(20, 20, 6, 1, "#0c0f13");
      art(28, 20, ["#..#.#", "...#.."], { "#": BLACK[1] }); at(5, 24, 4, 1, BLACK[0]); at(31, 24, 4, 1, BLACK[0]);
    },
    ps3({ at, box }) {
      at(6, 7, 28, 1, BLACK[0]); at(3, 8, 34, 1, BLACK[0]); box(1, 9, 38, 13, BLACK); at(4, 8, 32, 2, "#434c59"); at(8, 8, 18, 1, "#8b97a6"); at(2, 14, 36, 1, "#c4ccd5"); at(6, 17, 18, 1, "#0c0f13"); at(30, 17, 2, 1, `*${RED}`); at(34, 17, 2, 1, "*#3e7bff"); at(5, 22, 30, 2, BLACK[0]); at(6, 22, 28, 1, "#0c0f13");
    },
    gamecube({ at, box }) {
      box(7, 6, 26, 21, PURPLE); at(14, 1, 12, 1, PURPLE[0]); at(13, 2, 2, 5, PURPLE[0]); at(25, 2, 2, 5, PURPLE[0]); at(15, 2, 10, 1, PURPLE[1]);
      at(9, 8, 22, 9, PURPLE[3]); at(15, 8, 10, 9, PURPLE[0]); at(14, 10, 12, 5, PURPLE[0]); at(16, 9, 8, 7, "#322763"); at(18, 11, 4, 3, "#c9c0f5"); at(19, 10, 2, 5, "#c9c0f5"); at(19, 12, 2, 1, "#322763"); at(28, 9, 2, 1, `*${AMBER}`);
      [10, 16, 21, 27].forEach((x) => { at(x, 20, 3, 3, PURPLE[0]); at(x + 1, 21, 1, 1, "#0f0b22"); }); at(10, 18, 9, 1, PURPLE[0]); at(21, 18, 9, 1, PURPLE[0]); at(9, 27, 4, 1, PURPLE[0]); at(27, 27, 4, 1, PURPLE[0]);
    },
    dreamcast({ at, box }) {
      box(3, 6, 34, 18, WHITE); at(9, 8, 22, 10, WHITE[3]); at(10, 7, 20, 12, WHITE[3]); at(11, 8, 18, 10, "#f4f7f9");
      at(17, 9, 6, 8, WHITE[3]); at(16, 10, 8, 6, WHITE[3]); at(18, 10, 4, 6, "#f4f7f9"); at(17, 11, 6, 4, "#f4f7f9"); at(19, 12, 2, 2, "#ff7a1a");
      [6, 14, 22, 30].forEach((x) => { at(x, 20, 4, 2, WHITE[0]); at(x + 1, 21, 2, 1, "#2a3138"); }); at(33, 9, 2, 1, "*#ff7a1a"); at(5, 24, 5, 1, WHITE[0]); at(30, 24, 5, 1, WHITE[0]);
    },
    handheld({ at, box, screen }) {
      box(1, 6, 38, 18, GREY); screen(10, 8, 20, 14, "#3a7f4c"); at(11, 17, 18, 4, "*#7a4a21"); at(11, 16, 18, 1, "*#63d96d"); at(14, 12, 4, 1, "*#e8ffe8"); at(21, 13, 2, 3, `*${RED}`); at(25, 10, 2, 2, `*${AMBER}`);
      at(5, 10, 2, 6, GREY[0]); at(3, 12, 6, 2, GREY[0]); at(34, 10, 2, 2, RED); at(32, 13, 2, 2, "#3e7bff"); at(36, 13, 1, 2, GREY[0]); at(33, 19, 3, 1, GREY[3]); at(33, 21, 3, 1, GREY[3]); at(4, 19, 4, 1, GREY[3]);
    },
    terminal({ at, box, keys, screen }) {
      box(6, 1, 28, 19, GREY); screen(8, 3, 24, 14, "#0c2415");
      [[10, 5, 9], [10, 7, 15], [10, 9, 6], [18, 9, 8], [10, 11, 12], [10, 13, 3]].forEach(([x, y, w]) => at(x, y, w, 1, `*${GREEN}`)); at(14, 13, 2, 2, "*#b6ffc6"); at(30, 18, 2, 1, `*${GREEN}`);
      at(12, 20, 16, 1, GREY[3]); box(3, 22, 34, 7, GREY); keys(6, 23, 14, 2, GREY[0]); at(12, 27, 14, 1, WHITE[1]);
    },
    browser({ at, box, art, screen }) {
      box(4, 1, 32, 23, BEIGE); screen(6, 3, 28, 17, "#c3c7cb"); at(7, 4, 26, 2, "*#10218b"); at(8, 7, 17, 2, "*#ffffff"); at(27, 7, 2, 2, "*#7f868d"); at(30, 7, 2, 2, "*#7f868d"); at(7, 10, 26, 9, "*#ffffff");
      art(9, 11, [".####.", "#g##g#", "##gg##", "#gg###", "###gg#", ".####."], { "#": "*#2577d8", g: "*#46c25a" }); at(17, 12, 13, 1, "*#2a3138"); at(17, 14, 10, 1, "*#2577d8"); at(17, 16, 12, 1, "*#2a3138");
      at(31, 21, 2, 1, `*${GREEN}`); at(14, 24, 12, 2, BEIGE[3]); at(10, 26, 20, 2, BEIGE[0]); at(11, 26, 18, 1, BEIGE[2]);
    },
    other({ at, box }) {
      box(5, 9, 30, 14, GREY); at(8, 12, 24, 3, "#1b222a"); at(9, 13, 9, 1, `*${TEAL}`); at(8, 18, 2, 2, `*${GREEN}`); at(12, 18, 2, 2, `*${AMBER}`); at(16, 18, 2, 2, `*${TEAL}`); at(23, 18, 9, 2, GREY[3]); at(8, 23, 4, 1, GREY[0]); at(28, 23, 4, 1, GREY[0]);
    },
    nas({ at, box }) {
      box(8, 1, 24, 27, WHITE); at(10, 3, 9, 19, WHITE[3]); at(21, 3, 9, 19, WHITE[3]); at(11, 4, 7, 17, "#39424d"); at(22, 4, 7, 17, "#39424d"); at(12, 5, 5, 1, "#6a7683"); at(23, 5, 5, 1, "#6a7683"); at(13, 18, 3, 1, "#6a7683"); at(24, 18, 3, 1, "#6a7683");
      at(11, 24, 2, 1, `*${GREEN}`); at(15, 24, 2, 1, `*${GREEN}`); at(19, 24, 2, 1, "*#3e9bff"); at(27, 23, 3, 3, WHITE[0]); at(10, 28, 4, 1, WHITE[0]); at(26, 28, 4, 1, WHITE[0]);
    },
    ssd({ at, box }) {
      box(6, 6, 28, 18, DARK); at(9, 9, 22, 8, "#e3e8ec"); at(9, 9, 22, 2, TEAL); at(11, 13, 9, 1, "#5b6670"); at(11, 15, 13, 1, "#9aa5b0"); at(26, 13, 3, 3, "#5b6670"); for (let x = 10; x < 22; x += 2) at(x, 21, 1, 2, "#ffd873"); at(29, 20, 1, 1, `*${GREEN}`);
      [[7, 7], [32, 7], [7, 22], [32, 22]].forEach(([x, y]) => at(x, y, 1, 1, "#8a94a1"));
    },
    hdd({ at, box }) {
      box(9, 0, 22, 29, GREY); at(12, 4, 16, 14, GREY[3]); at(11, 6, 18, 10, GREY[3]); at(13, 5, 14, 12, "#e9eef2"); at(12, 7, 16, 8, "#e9eef2"); at(15, 7, 10, 1, "#ffffff"); at(18, 9, 4, 4, GREY[0]); at(19, 10, 2, 2, "#e9eef2");
      for (let i = 0; i < 8; i++) at(25 - i, 21 - i, 2, 2, "#5b6670"); at(23, 20, 5, 5, GREY[0]); at(24, 21, 3, 3, GREY[1]); at(12, 22, 7, 4, "#1e6b3c"); at(13, 23, 2, 1, "#ffd873"); at(16, 23, 2, 1, "#ffd873");
    },
  };

  const NAMES = Object.keys(MACHINES), kept = {};
  /* The picture as [colour, is it light, path], one path for each colour */
  function paths(name) {
    if (kept[name]) return kept[name];
    const tools = canvas(), found = {};
    MACHINES[name](tools);
    tools.grid.forEach((row, y) => {
      for (let x = 0, start; x < W; x = Math.max(x, start + 1)) {
        for (start = x; x < W && row[x] === row[start]; x++);
        if (row[start]) found[row[start]] = `${found[row[start]] || ""}M${start} ${y}h${x - start}v1h-${x - start}z`;
        start = x - 1;
      }
    });
    return (kept[name] = Object.entries(found).map(([colour, path]) => [colour.replace("*", ""), colour[0] === "*", path]));
  }
  return { names: NAMES, paths, size: `0 0 ${W} ${H}` };
})();
