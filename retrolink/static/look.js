"use strict";
/* Loaded before the page is drawn, so CRT mode never appears a moment late */
const applyCrt = () => document.documentElement.classList.toggle("crt", localStorage.getItem("crt") === "1");
applyCrt();
