"use strict";
/* Loaded before the page is drawn, so it never flashes in the wrong colours.
   Colours are "dark" unless this browser chose "light", or "auto" to follow the computer. */

const lightWanted = matchMedia("(prefers-color-scheme: light)");
const isLight = () => { const chosen = localStorage.getItem("colours"); return chosen === "light" || chosen === "auto" && lightWanted.matches; };

function applyColours() {
  document.documentElement.classList.toggle("light", isLight());
  document.documentElement.classList.toggle("crt", localStorage.getItem("crt") === "1");
}
applyColours();
