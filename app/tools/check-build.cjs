// After a Windows build: the native module that lets the window attach to 3ds Max must be in the package.
const fs = require("fs");
const path = require("path");
const f = path.join(__dirname, "..", "release", "win-unpacked", "resources", "app.asar.unpacked", "node_modules", "@koromix", "koffi-win32-x64", "win32_x64", "koffi.node");
if (!fs.existsSync(f)) { console.error("BUILD INCOMPLETE: missing " + f + "\nRun: npm install --force --no-save @koromix/koffi-win32-x64"); process.exit(1); }
console.log("ok: koffi for Windows is in the package");

// Every channel the page calls (preload.cjs) must have a handler in the main process, or the call fails with
// "No handler registered" (the library's Add folder did, from a stale main.cjs).
const read = (p) => fs.readFileSync(path.join(__dirname, "..", "electron", p), "utf8");
const pre = read("preload.cjs"), main = read("main.cjs");
const all = (s, rx) => new Set([...s.matchAll(rx)].map((m) => m[1]));
const handled = new Set([...all(main, /ipcMain\.handle\("(sm:[\w-]+)"/g), ...all(main, /ipcMain\.on\("(sm:[\w-]+)"/g)]);
const missing = [...all(pre, /ipcRenderer\.(?:invoke|send)\("(sm:[\w-]+)"/g)].filter((c) => !handled.has(c));
if (missing.length) { console.error("BUILD INCOMPLETE: main.cjs has no handler for " + missing.join(", ")); process.exit(1); }
console.log("ok: every IPC channel of preload.cjs has a handler in main.cjs");
