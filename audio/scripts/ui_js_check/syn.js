const src = imports.gi.GLib.file_get_contents("ui_script0.js")[1];
const code = imports.byteArray.toString(src);
try { new Function(code); print("JS SYNTAX OK, bytes=" + code.length); } catch (e) { print("JS SYNTAX ERROR: " + e); }
